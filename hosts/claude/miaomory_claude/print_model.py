"""用本机 `claude -p` 实现引擎的后台模型（docs/CLAUDE_CODE_DESIGN.md 第 7 节）。用的是用户已经登录的 Claude Code 订阅，不要 API key。

一次调用 = 一个 `claude -p` 子进程：系统提示词写进文件，用 --system-prompt-file 整个替换默认提示词（固定文字，不含用户数据）；
材料从标准输入写进去（ps 看不到）。不用 --bare：bare 模式不读订阅登录。
三道保险防止插件自己的钩子在后台调用里再触发：① --safe-mode、--setting-sources ""、disableAllHooks；
② 子进程环境里 MIAOMORY_INTERNAL=1；③ 工作目录是专用的 run/exec-cwd，钩子见到这个 cwd 就退出。
"""
import hashlib
import json
import os
from miaomory.oscompat import atomic_text
import re
from miaomory.oscompat import child_group_kwargs, kill_tree, platform_env_keep, command_prefix
import subprocess
import time
from typing import List, Optional

from miaomory.model import ModelContentError, ModelTransientError

from . import health, settings

# ---------------------------------------------------------------- 环境变量白名单（7.2）
ENV_KEEP = {"HOME", "PATH", "USER", "LOGNAME", "LANG", "TMPDIR", "SHELL", "TZ", "CLAUDE_CONFIG_DIR", "XDG_CONFIG_HOME",
            "NODE_EXTRA_CA_CERTS", "SSL_CERT_FILE", "NODE_USE_SYSTEM_CA"} | platform_env_keep()
ENV_PREFIX = ("LC_",)
ENV_SUFFIX = ("_PROXY", "_proxy")
INHERIT_KEEP = {"ANTHROPIC_API_KEY", "ANTHROPIC_BASE_URL", "CLAUDE_CODE_OAUTH_TOKEN"}
INHERIT_PREFIX = ("CLAUDE_CODE_USE_", "AWS_", "ANTHROPIC_DEFAULT_")

# ---------------------------------------------------------------- 参数（7.6）
REQUIRED = ("-p", "--model", "--output-format", "--system-prompt", "--tools")
ISOLATION = ("--safe-mode", "--setting-sources")
OPTIONAL = ("--effort", "--strict-mcp-config", "--disable-slash-commands", "--no-session-persistence", "--settings",
            "--safe-mode", "--setting-sources", "--system-prompt-file")
NOT_IN_HELP = ("--system-prompt-file",)  # 帮助里没列、但确实有的：不看帮助，被拒了才不传
FLAG = re.compile(r"(?<![\w-])(--[A-Za-z][A-Za-z0-9-]*|-p)\b")
UNKNOWN_OPT = re.compile(r"unknown option '?\"?(--[A-Za-z][A-Za-z0-9-]*)", re.I)

# ---------------------------------------------------------------- 失败的字样（7.5），全部小写比较
MODEL_RE = re.compile(r"is not a recognized model id|\bmodel\b.{0,80}\bnot found\b|issue with the selected model|"
                      r"is not available with the|does not support this model|restricted by your organization", re.I | re.S)
AUTH_WORDS = ["not logged in", "please run /login", "login expired", "authentication required", "invalid api key", "oauth token",
              "401", "could not resolve authentication method", "account is on hold"]
QUOTA_WORDS = ["you've hit your", "you have hit your", "usage credits", "credit balance is too low", "spend limit"]
RATE_WORDS = ["request rejected (429)", "temporarily limiting requests", "rate limit", "rate_limit", "429"]
NETWORK_WORDS = ["api error: 500", "api error: 502", "api error: 503", "api error: 504", "529", "overloaded", "high load",
                 "timed out", "no response from api", "stream idle timeout", "connection", "unable to connect",
                 "socket is closed", "ssl certificate", "proxy", "econnreset", "enotfound", "network"]
FILTER_WORDS = ["violate our usage policy", "unable to respond to this request", "can't help with this", "safeguards flagged",
                "blocked by content filtering"]
TOO_LONG_WORDS = ["prompt is too long", "input is too long", "request too large", "output token maximum"]
PROBE_SYSTEM = "PROBE：这是一次连通性探路调用。只输出 JSON：{\"ok\": true}"
PROBE_USER = "只输出 JSON：{\"ok\": true}"
INLINE_SYSTEM = "Follow the instructions in the user message exactly. Output only what they ask for."
AUTH_CHECK_EVERY = 3600


def child_env(cfg: dict, effort: str) -> dict:
    env = {}
    inherit = (cfg["claude"].get("auth_env") or "stored-login") == "inherit"
    for k, v in os.environ.items():
        if k in ENV_KEEP or k.startswith(ENV_PREFIX) or k.endswith(ENV_SUFFIX):
            env[k] = v
        elif inherit and (k in INHERIT_KEEP or k.startswith(INHERIT_PREFIX)):
            env[k] = v
    # Desktop-launched workers may not inherit the proxy used by the user's terminal.
    proxy = cfg["claude"].get("https_proxy")
    if proxy and not any(k.upper() == "HTTPS_PROXY" for k in env):
        env["HTTPS_PROXY"] = proxy
    env[f"{settings.ENV}_INTERNAL"] = "1"
    env["CLAUDE_CODE_EFFORT_LEVEL"] = effort
    env["CLAUDE_CODE_SKIP_PROMPT_HISTORY"] = "1"
    env["CLAUDE_CODE_MAX_RETRIES"] = str(int(cfg["claude"].get("max_retries", 2)))
    env["DISABLE_AUTOUPDATER"] = "1"
    return env


class ModelUnknown(Exception):
    pass


class FlagRejected(Exception):
    def __init__(self, flag):
        super().__init__(flag)
        self.flag = flag


class ClaudePrintModel:
    def __init__(self, cfg: dict, data_home: Optional[str] = None, log=None):
        self.cfg = cfg
        self.home = os.path.abspath(data_home or settings.home())  # claude 在另一个工作目录里启动，路径必须是绝对的
        self.log = log or (lambda *a: None)
        self._probe = (0.0, None)
        self._auth = (0.0, None)
        self.tool_violations = 0
        self.last_usage = None
        self.calls = 0

    @property
    def name(self) -> str:
        return self.cfg["claude"]["model"]

    @property
    def effort(self) -> str:
        e = str(self.cfg["claude"].get("effort") or "low").lower()
        return e if e in settings.EFFORTS else "low"

    def _cwd(self) -> str:
        d = os.path.join(self.home, "run", "exec-cwd")
        os.makedirs(d, exist_ok=True)
        return d

    # ---------------------------------------------------------------- 本机 claude 的能力（缓存 24 小时，按路径区分）
    def _caps_path(self) -> str:
        return os.path.join(self.home, "cache", "claude_caps.json")

    def _caps_all(self) -> dict:
        try:
            with open(self._caps_path(), encoding="utf-8") as f:
                d = json.load(f)
            return d if isinstance(d, dict) else {}
        except Exception:
            return {}

    def _caps_save(self, bin_: str, c: dict):
        allc = self._caps_all()
        allc[bin_] = c
        try:
            os.makedirs(os.path.dirname(self._caps_path()), exist_ok=True)
            with atomic_text(self._caps_path()) as f:
                json.dump(allc, f, ensure_ascii=False)
        except OSError:
            pass

    def caps(self, bin_: str) -> dict:
        c = self._caps_all().get(bin_)
        if isinstance(c, dict) and time.time() - c.get("at", 0) < 86400:
            return c
        ver, flags = "", []
        env = child_env(self.cfg, self.effort)
        try:
            r = subprocess.run(command_prefix(bin_) + ["--version"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30, env=env, cwd=self._cwd(),
                               stdin=subprocess.DEVNULL)
            ver = (r.stdout or "").strip()
            r = subprocess.run(command_prefix(bin_) + ["--help"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30, env=env, cwd=self._cwd(),
                               stdin=subprocess.DEVNULL)
            flags = sorted(set(FLAG.findall(r.stdout or "")))
        except Exception:
            pass
        old = c if isinstance(c, dict) else {}
        c = {"version": ver, "flags": flags, "rejected": old.get("rejected", []) if old.get("version") == ver else [],
             "at": time.time()}
        self._caps_save(bin_, c)
        return c

    def reject(self, bin_: str, flag: str):
        c = self.caps(bin_)
        if flag not in c["rejected"]:
            c["rejected"].append(flag)
            self._caps_save(bin_, c)

    @staticmethod
    def has(caps: dict, flag: str) -> bool:
        if flag in (caps.get("rejected") or []):
            return False
        flags = caps.get("flags") or []
        if not flags:  # 帮助读不出来：当作都有，被拒了再去掉
            return True
        return flag in flags or flag in NOT_IN_HELP

    @classmethod
    def missing_required(cls, caps: dict) -> List[str]:
        flags = caps.get("flags") or []
        if not flags:
            return []
        miss = [f for f in REQUIRED if f not in flags and not (f == "-p" and "--print" in flags)]
        if not any(f in flags and f not in (caps.get("rejected") or []) for f in ISOLATION):
            miss.append(" 或 ".join(ISOLATION))
        return miss

    # ---------------------------------------------------------------- 命令行（7.1）
    def system_file(self, system: str, task: str) -> str:
        d = os.path.join(self.home, "run", "prompts")
        os.makedirs(d, mode=0o700, exist_ok=True)
        h = hashlib.sha256(system.encode("utf-8")).hexdigest()[:12]
        p = os.path.join(d, f"{re.sub(r'[^a-z0-9_-]', '', task) or 'task'}-{h}.txt")
        if not os.path.exists(p):
            with atomic_text(p) as f:
                f.write(system)
        return p

    def build_args(self, bin_: str, model: str, system: str, task: str, caps: Optional[dict] = None, *,
                   output_format: str = "json") -> List[str]:
        caps = caps or {}
        c = self.cfg["claude"]
        args = [bin_, "-p", "--model", model]
        if self.has(caps, "--effort"):
            args += ["--effort", self.effort]
        channel = c.get("system_channel") or "file"
        if channel == "file" and self.has(caps, "--system-prompt-file"):
            args += ["--system-prompt-file", self.system_file(system, task)]
        elif channel == "inline":
            args += ["--system-prompt", INLINE_SYSTEM]
        else:
            args += ["--system-prompt", system]
        args += ["--output-format", output_format]
        if output_format == "stream-json":
            args.append("--verbose")
        args += ["--tools", ""]
        if self.has(caps, "--strict-mcp-config"):
            args.append("--strict-mcp-config")
        else:
            args += ["--disallowedTools", "mcp__*"]
        if self.has(caps, "--disable-slash-commands"):
            args.append("--disable-slash-commands")
        if not c.get("load_user_settings") and self.has(caps, "--setting-sources"):
            args += ["--setting-sources", ""]
        if self.has(caps, "--settings"):
            args += ["--settings", json.dumps({"disableAllHooks": True})]
        if self.has(caps, "--safe-mode"):
            args.append("--safe-mode")
        if self.has(caps, "--no-session-persistence"):
            args.append("--no-session-persistence")
        args += [str(x) for x in (c.get("extra_args") or [])]
        return args  # 不带位置参数：材料从标准输入给

    def stdin_for(self, system: str, user: str) -> str:
        return f"{system}\n\n{user}" if (self.cfg["claude"].get("system_channel") or "file") == "inline" else user

    # ---------------------------------------------------------------- 登录（7.6：启动时和之后每小时查一次，只读、不调模型）
    def auth_ok(self, bin_: str) -> bool:
        at, ok = self._auth
        if ok is not None and time.time() - at < AUTH_CHECK_EVERY:
            return ok
        try:
            r = subprocess.run(command_prefix(bin_) + ["auth", "status"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30,
                               env=child_env(self.cfg, self.effort), cwd=self._cwd(), stdin=subprocess.DEVNULL)
            ok = r.returncode == 0
        except Exception:
            ok = True  # 查不了就不拦，让真正的调用去报错
        self._auth = (time.time(), ok)
        return ok

    # ---------------------------------------------------------------- 一次调用
    def complete(self, system: str, user: str, *, task: str) -> str:
        bin_ = settings.claude_bin(self.cfg)
        if not bin_:
            raise ModelTransientError("unavailable", "找不到 claude 可执行文件")
        if not self.auth_ok(bin_):
            health.mark("auth")
            raise ModelTransientError("auth", "claude auth status 显示没有登录")
        model = self.name
        names = [model] + [x for x in (self.cfg["claude"].get("fallback") or []) if x != model]
        for name in names:
            try:
                out = self._run(bin_, name, system, user, task)
                health.mark("ok")
                return out
            except ModelUnknown:
                self.log("model_unknown", name)
                continue
            except ModelTransientError as e:
                health.mark(e.kind)
                raise
        raise ModelTransientError("unavailable", "配置的模型和备选模型都不可用")

    def _exec(self, bin_: str, model: str, system: str, user: str, task: str):
        caps = self.caps(bin_)
        miss = self.missing_required(caps)
        if miss:
            self.log("claude_too_old", caps.get("version"), miss)
            raise ModelTransientError("unavailable", f"本机 claude 版本太旧，缺少参数：{', '.join(miss)}")
        args = self.build_args(bin_, model, system, task, caps)
        timeout = int(self.cfg["model"].get("call_timeout_sec", 240))
        t0 = time.time()
        try:
            p = subprocess.Popen(command_prefix(args[0]) + args[1:], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                 cwd=self._cwd(), env=child_env(self.cfg, self.effort), **child_group_kwargs())
        except OSError as e:
            raise ModelTransientError("unavailable", f"启动 claude 失败：{e}")
        try:
            out, err = p.communicate(self.stdin_for(system, user).encode("utf-8"), timeout=timeout)
        except subprocess.TimeoutExpired:
            kill_tree(p)
            p.communicate()
            raise ModelTransientError("timeout", f"超过 {timeout} 秒")
        self.calls += 1
        return p.returncode, out.decode("utf-8", "replace"), err.decode("utf-8", "replace"), time.time() - t0

    @staticmethod
    def result_of(stdout: str) -> Optional[dict]:
        s = stdout.strip()
        try:
            d = json.loads(s)
            if isinstance(d, dict) and d.get("type") == "result":
                return d
        except Exception:
            pass
        found = None
        for line in s.split("\n"):
            try:
                d = json.loads(line)
            except Exception:
                continue
            if isinstance(d, dict) and d.get("type") == "result":
                found = d
        return found

    @staticmethod
    def usage_of(res: dict, secs: float) -> dict:
        u = res.get("usage") or {}
        mu = res.get("modelUsage") or {}
        return {"input_tokens": int(u.get("input_tokens") or 0) + int(u.get("cache_creation_input_tokens") or 0)
                + int(u.get("cache_read_input_tokens") or 0),
                "cached_input_tokens": int(u.get("cache_read_input_tokens") or 0),
                "output_tokens": int(u.get("output_tokens") or 0),
                "cost_usd": float(res.get("total_cost_usd") or 0.0),
                "model": ",".join(mu.keys()) if isinstance(mu, dict) else "", "seconds": round(secs, 2)}

    def _run(self, bin_: str, model: str, system: str, user: str, task: str) -> str:
        for _ in range(len(OPTIONAL) + 1):
            try:
                return self._run_once(bin_, model, system, user, task)
            except FlagRejected as e:
                self.log("flag_rejected", e.flag)
                self.reject(bin_, e.flag)
        raise ModelTransientError("unavailable", "参数一直被拒")

    def _run_once(self, bin_: str, model: str, system: str, user: str, task: str) -> str:
        code, stdout, stderr, secs = self._exec(bin_, model, system, user, task)
        res = self.result_of(stdout)
        if res:
            self.last_usage = self.usage_of(res, secs)
            if int(res.get("num_turns") or 1) > 1 or res.get("permission_denials"):
                self.tool_violations += 1
                self.log("tool_violation", task, res.get("num_turns"), len(res.get("permission_denials") or []))
        text = str((res or {}).get("result") or "")
        if code == 0 and res and not res.get("is_error") and text.strip():
            return text
        if code == 0 and res and not res.get("is_error"):
            raise ModelContentError("json", "回答是空的")
        blob = (text + "\n" + stderr + "\n" + ("" if res else stdout))[-4000:]
        self.log("claude_failed", task, code, self.short(blob))
        kind = self.classify(blob)
        if kind == "flag":
            flag = UNKNOWN_OPT.search(blob).group(1)
            if flag in OPTIONAL or flag == "--disallowedTools":
                raise FlagRejected(flag)
            raise ModelTransientError("unavailable", f"本机 claude 不认必需的参数 {flag}，版本太旧")
        if kind == "model":
            raise ModelUnknown(model)
        if kind in ("auth", "quota", "rate_limit", "network"):
            raise ModelTransientError(kind, self.short(blob))
        if kind in ("filter", "too_long"):
            raise ModelContentError(kind, self.short(blob))
        # 认不出的失败：打一次探路调用。探路成功说明服务是好的，问题出在这一批内容上
        if self._probe_ok(bin_, model):
            raise ModelContentError("filter", "未识别的失败，探路调用成功：" + self.short(blob))
        raise ModelTransientError("unavailable", "未识别的失败，探路调用也失败：" + self.short(blob))

    @staticmethod
    def classify(blob: str) -> str:
        """按 7.5 的顺序认失败。登录、额度在内容被挡之前：绝不能把这两种误判成内容原因。"""
        low = blob.lower()
        if UNKNOWN_OPT.search(blob):
            return "flag"
        if MODEL_RE.search(blob):
            return "model"
        if any(w in low for w in AUTH_WORDS):
            return "auth"
        if any(w in low for w in QUOTA_WORDS):
            return "quota"
        if any(w in low for w in RATE_WORDS):
            return "rate_limit"
        if any(w in low for w in NETWORK_WORDS):
            return "network"
        if any(w in low for w in FILTER_WORDS):
            return "filter"
        if any(w in low for w in TOO_LONG_WORDS):
            return "too_long"
        return "unknown"

    def _probe_ok(self, bin_: str, model: str) -> bool:
        at, ok = self._probe
        if ok is not None and time.time() - at < 60:
            return ok
        try:
            code, stdout, _, _ = self._exec(bin_, model, PROBE_SYSTEM, PROBE_USER, "probe")
            res = self.result_of(stdout)
            ok = code == 0 and bool(res) and not res.get("is_error") and '"ok"' in str(res.get("result") or "")
        except ModelTransientError:
            ok = False
        self._probe = (time.time(), ok)
        return ok

    @staticmethod
    def short(s: str) -> str:
        from miaomory.core.newmem_opt import mask_secrets
        s = re.sub(r"\s+", " ", s).strip()
        return mask_secrets(s[-300:])
