"""用本机 `codex exec` 实现引擎的后台模型（docs/DESIGN.md 6.6）。用的是用户已经登录的 Codex 账号，不要 API key。

一次调用 = 一个 codex exec 子进程：系统提示词经 -c developer_instructions 传（固定文字，不含用户数据），
材料从标准输入写进去（ps 看不到）。三道保险防止插件自己的钩子在后台调用里再触发：
① --disable hooks / --disable plugins / --ignore-user-config；② 子进程环境里 MIAOMORY_INTERNAL=1；
③ 子进程的工作目录是专用的 run/exec-cwd，钩子见到这个 cwd 就退出。
"""
import json
import os
import re
from miaomory.oscompat import child_group_kwargs, kill_tree, platform_env_keep, command_prefix
import subprocess
import time
import uuid
from typing import List, Optional

from miaomory.model import ModelContentError, ModelTransientError, drop_nulls

from . import settings

HERE = os.path.dirname(os.path.abspath(__file__))
ENV_KEEP = {"HOME", "PATH", "USER", "LOGNAME", "LANG", "TMPDIR", "SHELL", "TZ", "CODEX_HOME", "CODEX_SQLITE_HOME",
            "CODEX_CA_CERTIFICATE", "SSL_CERT_FILE", "CODEX_API_KEY", "CODEX_ACCESS_TOKEN"} | platform_env_keep()
ENV_PREFIX = ("LC_", "OPENAI_")
ENV_SUFFIX = ("_PROXY", "_proxy")
TRANSIENT_WORDS = ["network", "connection", "connect", "dns", "tls", "ssl", "timed out", "timeout", "429", "rate limit",
                   "rate_limit", "too many requests", "usage limit", "quota", "500", "502", "503", "504", "overloaded",
                   "unauthorized", "401", "403", "not logged in", "login", "token expired", "expired token", "unavailable",
                   "temporarily", "eof", "broken pipe", "reset by peer"]
CONTENT_WORDS = ["content policy", "content_policy", "content filter", "content_filter", "safety", "refus", "flagged",
                 "violat", "cyber"]
MODEL_WORDS = re.compile(r"model.{0,40}(not found|not supported|unsupported|unknown|does not exist|unavailable|not available)", re.I | re.S)
PROBE_SYSTEM = "PROBE：这是一次连通性探路调用。只输出 JSON：{\"ok\": true}"
PROBE_USER = "只输出 JSON：{\"ok\": true}"
TOOL_ITEMS = ("command_execution", "mcp_tool_call", "web_search", "file_change", "patch", "tool_call", "function_call")


def toml_string(s: str) -> str:
    """TOML 基本字符串：反斜杠、双引号、控制字符转义，其余字符（中文、表情）原样保留。"""
    out = ['"']
    for ch in s:
        o = ord(ch)
        if ch == "\\":
            out.append("\\\\")
        elif ch == '"':
            out.append('\\"')
        elif ch == "\n":
            out.append("\\n")
        elif ch == "\t":
            out.append("\\t")
        elif ch == "\r":
            out.append("\\r")
        elif o < 0x20 or o == 0x7f:
            out.append(f"\\u{o:04x}")
        else:
            out.append(ch)
    out.append('"')
    return "".join(out)


def toml_unescape(s: str) -> str:
    """测试和假 codex 用：把 toml_string 的结果还原。"""
    assert s.startswith('"') and s.endswith('"')
    body, out, i = s[1:-1], [], 0
    while i < len(body):
        ch = body[i]
        if ch == "\\":
            nx = body[i + 1]
            if nx == "u":
                out.append(chr(int(body[i + 2:i + 6], 16)))
                i += 6
                continue
            if nx == "U":
                out.append(chr(int(body[i + 2:i + 10], 16)))
                i += 10
                continue
            out.append({"n": "\n", "t": "\t", "r": "\r", "\\": "\\", '"': '"', "b": "\b", "f": "\f"}[nx])
            i += 2
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def child_env() -> dict:
    env = {}
    for k, v in os.environ.items():
        if k in ENV_KEEP or k.startswith(ENV_PREFIX) or k.endswith(ENV_SUFFIX):
            env[k] = v
    env[f"{settings.ENV}_INTERNAL"] = "1"
    return env


class ModelUnknown(Exception):
    pass


class CodexExecModel:
    def __init__(self, cfg: dict, data_home: Optional[str] = None, log=None):
        self.cfg = cfg
        self.home = os.path.abspath(data_home or settings.home())  # codex 在另一个工作目录里启动，路径必须是绝对的
        self.name = cfg["model"]["name"]
        self.log = log or (lambda *a: None)
        self._probe = (0.0, None)
        self.tool_violations = 0
        self.last_usage = None
        self.last_model = None

    # ---------------------------------------------------------------- 本机 codex 的能力
    def caps(self, bin_: str) -> dict:
        p = os.path.join(self.home, "cache", "codex_caps.json")
        try:
            c = json.load(open(p, encoding="utf-8"))
            if c.get("bin") == bin_ and time.time() - c.get("at", 0) < 86400:
                return c
        except Exception:
            pass
        feats, ver = [], ""
        try:
            r = subprocess.run(command_prefix(bin_) + ["--version"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=20, env=child_env())
            ver = (r.stdout or "").strip()
            r = subprocess.run(command_prefix(bin_) + ["features", "list"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=20, env=child_env(),
                               cwd=self._cwd())
            for line in (r.stdout or "").split("\n"):
                parts = line.split()  # 「名字  阶段（可能是两个词）  true/false」；已移除的不算
                if len(parts) >= 3 and parts[-1] in ("true", "false") and "removed" not in parts[1:-1]:
                    feats.append(parts[0])
        except Exception:
            pass
        c = {"bin": bin_, "version": ver, "features": feats, "at": time.time()}
        try:
            os.makedirs(os.path.dirname(p), exist_ok=True)
            json.dump(c, open(p, "w", encoding="utf-8"))
        except OSError:
            pass
        return c

    def _cwd(self) -> str:
        d = os.path.join(self.home, "run", "exec-cwd")
        os.makedirs(d, exist_ok=True)
        return d

    # ---------------------------------------------------------------- 命令行
    def build_args(self, bin_: str, model: str, system: str, task: str, out_file: str, caps: Optional[dict] = None) -> List[str]:
        m = self.cfg["model"]
        cx = self.cfg["codex"]
        feats = set((caps or {}).get("features") or [])
        args = [bin_, "exec", "--ephemeral", "--skip-git-repo-check"]
        if cx.get("ignore_user_config", True):
            args.append("--ignore-user-config")
        args += ["--ignore-rules", "-s", "read-only", "-C", self._cwd(), "-m", model,
                 "-c", f"model_reasoning_effort={toml_string(m.get('reasoning_effort', 'low'))}"]
        if m.get("system_channel", "developer") == "developer":
            args += ["-c", f"developer_instructions={toml_string(system)}"]
        args += ["-c", "project_doc_max_bytes=0", "-c", 'web_search="disabled"', "-c", "skills.include_instructions=false",
                 "-c", "skills.bundled.enabled=false", "-c", "notify=[]"]
        for f in cx.get("disable_features") or []:
            if not feats or f in feats:  # 只传本机确实有的名字：写错会让 codex 直接报错退出
                args += ["--disable", f]
        if m.get("output_mode") == "schema":
            sp = os.path.join(HERE, "schemas", f"{task}.json")
            if os.path.exists(sp):
                args += ["--output-schema", sp]
        args += ["--json", "-o", out_file, "--color", "never"]
        args += list(cx.get("extra_args") or [])
        args.append("-")
        return args

    # ---------------------------------------------------------------- 一次调用
    def complete(self, system: str, user: str, *, task: str) -> str:
        # 家族名（luna）每次换成本机模型表里最新的型号；写死的型号下架了，先换同一家族最新的，最后才用备选
        names = settings.model_candidates(self.cfg)
        for i, name in enumerate(names):
            try:
                out = self._run(name, system, user, task)
                if i:
                    self.log("model_fallback_used", name)
                self.last_model = name
                return out
            except ModelUnknown:
                self.log("model_unknown", name)
                continue
        raise ModelTransientError("unavailable", "配置的模型和备选模型都不可用")

    def _exec(self, model: str, system: str, user: str, task: str):
        bin_ = settings.codex_bin(self.cfg)
        if not bin_:
            raise ModelTransientError("unavailable", "找不到 codex 可执行文件")
        tmp = os.path.join(self.home, "run", "tmp")
        os.makedirs(tmp, exist_ok=True)
        out_file = os.path.join(tmp, f"{uuid.uuid4().hex}.out")
        args = self.build_args(bin_, model, system, task, out_file, self.caps(bin_))
        stdin = user if self.cfg["model"].get("system_channel", "developer") == "developer" else f"{system}\n\n{user}"
        timeout = int(self.cfg["model"].get("call_timeout_sec", 240))
        try:
            p = subprocess.Popen(command_prefix(args[0]) + args[1:], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                 cwd=self._cwd(), env=child_env(), **child_group_kwargs())
        except OSError as e:
            raise ModelTransientError("unavailable", f"启动 codex 失败：{e}")
        try:
            out, err = p.communicate(stdin.encode("utf-8"), timeout=timeout)
        except subprocess.TimeoutExpired:
            kill_tree(p)
            p.communicate()
            self._rm(out_file)
            raise ModelTransientError("timeout", f"超过 {timeout} 秒")
        text = ""
        if os.path.exists(out_file):
            text = open(out_file, encoding="utf-8", errors="replace").read()
        self._rm(out_file)
        return p.returncode, text, out.decode("utf-8", "replace"), err.decode("utf-8", "replace")

    @staticmethod
    def _rm(p):
        try:
            os.remove(p)
        except OSError:
            pass

    def _events(self, stdout: str):
        usage, tool = None, []
        for line in stdout.split("\n"):
            try:
                ev = json.loads(line)
            except Exception:
                continue
            if ev.get("type") == "turn.completed":
                usage = ev.get("usage")
            item = ev.get("item") or {}
            it = str(item.get("type") or item.get("item_type") or "")
            if it and it not in ("agent_message", "assistant_message", "reasoning", "message") and any(t in it for t in TOOL_ITEMS):
                tool.append(it + ":" + str(item.get("command") or item.get("tool") or item.get("name") or "")[:80])
        return usage, tool

    def _run(self, model: str, system: str, user: str, task: str) -> str:
        code, text, stdout, stderr = self._exec(model, system, user, task)
        usage, tool = self._events(stdout)
        self.last_usage = usage
        if tool:
            self.tool_violations += 1
            self.log("tool_violation", task, tool[:3])
        if code == 0 and text.strip():
            if self.cfg["model"].get("output_mode") == "schema":
                try:
                    return json.dumps(drop_nulls(json.loads(text)), ensure_ascii=False)
                except Exception:
                    return text
            return text
        if code == 0:
            raise ModelContentError("json", "回答是空的")
        blob = (stderr + "\n" + stdout)[-4000:]
        low = blob.lower()
        self.log("exec_failed", task, code, self._short(blob))
        if MODEL_WORDS.search(blob):
            raise ModelUnknown(model)
        if any(w in low for w in CONTENT_WORDS):
            raise ModelContentError("filter", self._short(blob))
        if any(w in low for w in TRANSIENT_WORDS):
            raise ModelTransientError("network", self._short(blob))
        # 认不出的失败：打一次探路调用。探路成功说明服务是好的，问题出在这一批内容上
        if self._probe_ok(model):
            raise ModelContentError("filter", "未识别的失败，探路调用成功：" + self._short(blob))
        raise ModelTransientError("unavailable", "未识别的失败，探路调用也失败：" + self._short(blob))

    def _probe_ok(self, model: str) -> bool:
        at, ok = self._probe
        if ok is not None and time.time() - at < 60:
            return ok
        try:
            code, text, _, _ = self._exec(model, PROBE_SYSTEM, PROBE_USER, "probe")
            ok = code == 0 and '"ok"' in text
        except ModelTransientError:
            ok = False
        self._probe = (time.time(), ok)
        return ok

    @staticmethod
    def _short(s: str) -> str:
        from miaomory.core.newmem_opt import mask_secrets
        s = re.sub(r"\s+", " ", s).strip()
        return mask_secrets(s[-300:])
