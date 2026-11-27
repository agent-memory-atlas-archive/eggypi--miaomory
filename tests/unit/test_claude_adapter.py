"""Claude Code 适配层的单元测试（docs/CLAUDE_CODE_DESIGN.md 11.3 各组）。不调真实 claude：用 tests/smoke/fake_claude。"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import datetime, timedelta

from tests.support.paths_claude import HOST, ROOT, SRC, tmp_home

FAKE = os.path.join(ROOT, "tests", "smoke", "fake_claude")
REAL_HOME = os.path.expanduser("~/.miaomory")
SECRET_ENV = {"ANTHROPIC_BASE_URL": "https://example.invalid", "ANTHROPIC_AUTH_TOKEN": "tok", "ANTHROPIC_API_KEY": "sk-x",
              "CLAUDE_CODE_EFFORT_LEVEL": "xhigh", "CLAUDE_CODE_OAUTH_TOKEN_FILE_DESCRIPTOR": "3", "CLAUDECODE": "1",
              "AWS_PROFILE": "p", "CLAUDE_EFFORT": "xhigh", "CLAUDE_PLUGIN_ROOT": "/x", "CLAUDE_PROJECT_DIR": "/y",
              "CLAUDE_CODE_ENTRYPOINT": "claude-desktop", "HTTPS_PROXY": "http://proxy.invalid:1"}


class EnvCase(unittest.TestCase):
    def setUp(self):
        self._env = dict(os.environ)
        self.home = tmp_home()
        self.assertNotEqual(os.path.abspath(self.home), REAL_HOME)
        for k in list(os.environ):
            if k.startswith(("MIAOMORY_", "FAKE_")):
                os.environ.pop(k)
        os.environ["MIAOMORY_HOME"] = self.home
        os.environ["MIAOMORY_CLAUDE_BIN"] = FAKE
        os.environ["MIAOMORY_NO_SPAWN"] = "1"
        os.environ["CLAUDE_CONFIG_DIR"] = os.path.join(self.home, "claude-config")  # 不读真实的 ~/.claude
        os.makedirs(os.environ["CLAUDE_CONFIG_DIR"])
        self.logdir = os.path.join(self.home, "fakelog")
        self.fake()

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self._env)

    def fake(self, mode="", **extra):
        with open(os.path.join(self.home, "fake_claude.json"), "w") as f:
            json.dump({"log": self.logdir, "mode": mode, **extra}, f)

    def logs(self):
        d = self.logdir
        return [json.load(open(os.path.join(d, f), encoding="utf-8")) for f in sorted(os.listdir(d)) if f.endswith(".json")] if os.path.isdir(d) else []

    def write_cfg(self, d):
        with open(os.path.join(self.home, "config.json"), "w", encoding="utf-8") as f:
            json.dump(d, f)

    def model(self, **claude):
        from miaomory_claude import settings
        from miaomory_claude.print_model import ClaudePrintModel
        if claude:
            settings.set_keys({f"claude.{k}": v for k, v in claude.items()})
        return ClaudePrintModel(settings.load())


# ==================================================================== 命令行、环境变量
class CommandLine(EnvCase):
    def test_args_and_stdin(self):
        m = self.model()
        out = m.complete("你为一位助理写今晚的复盘。系统提示词正文", "材料：用户说了一句话", task="nightly")
        self.assertTrue(out)
        (x,) = self.logs()
        a = x["argv"]
        self.assertEqual(a[0], "-p")
        self.assertEqual(a[a.index("--model") + 1], "haiku")
        self.assertEqual(a[a.index("--effort") + 1], "low")
        self.assertEqual(a[a.index("--output-format") + 1], "json")
        self.assertEqual(a[a.index("--tools") + 1], "")
        self.assertEqual(a[a.index("--setting-sources") + 1], "")
        self.assertEqual(json.loads(a[a.index("--settings") + 1]), {"disableAllHooks": True})
        for f in ("--strict-mcp-config", "--disable-slash-commands", "--safe-mode", "--no-session-persistence", "--system-prompt-file"):
            self.assertIn(f, a)
        self.assertNotIn("--bare", a)
        self.assertNotIn("--fallback-model", a)
        self.assertEqual(x["positional"], [])
        self.assertEqual(x["system"], "你为一位助理写今晚的复盘。系统提示词正文")
        sp = a[a.index("--system-prompt-file") + 1]
        if os.name != "nt":
            self.assertEqual(oct(os.stat(sp).st_mode & 0o777), "0o600")
        self.assertEqual(x["stdin"], "材料：用户说了一句话")
        self.assertNotIn("材料", " ".join(a))
        self.assertEqual(os.path.realpath(x["cwd"]), os.path.realpath(os.path.join(self.home, "run", "exec-cwd")))
        self.assertEqual(m.last_usage["cached_input_tokens"], 5)
        self.assertEqual(m.last_usage["model"], "claude-haiku-5-5")

    def test_system_channels(self):
        m = self.model(system_channel="arg")
        m.complete("你为一位助理写今晚的复盘。A", "材料", task="nightly")
        a = self.logs()[-1]["argv"]
        self.assertEqual(a[a.index("--system-prompt") + 1], "你为一位助理写今晚的复盘。A")
        m = self.model(system_channel="inline")
        m.complete("你为一位助理写今晚的复盘。B", "材料B", task="nightly")
        x = self.logs()[-1]
        self.assertEqual(x["stdin"], "你为一位助理写今晚的复盘。B\n\n材料B")
        self.assertEqual(x["task"], "nightly")

    def test_env_whitelist(self):
        os.environ.update(SECRET_ENV)
        self.model().complete("你为一位助理写今晚的复盘。", "x", task="nightly")
        env = self.logs()[-1]["env"]
        for k in SECRET_ENV:
            if k in ("CLAUDE_CODE_EFFORT_LEVEL", "HTTPS_PROXY"):
                continue
            self.assertNotIn(k, env, k)
        self.assertIn("HTTPS_PROXY", env)
        self.assertEqual(env["MIAOMORY_INTERNAL"], "1")
        self.assertEqual(env["CLAUDE_CODE_EFFORT_LEVEL"], "low")
        self.assertEqual(env["CLAUDE_CODE_MAX_RETRIES"], "2")
        for k in ("CLAUDE_CODE_SKIP_PROMPT_HISTORY", "DISABLE_AUTOUPDATER", "USERPROFILE" if os.name == "nt" else "HOME", "PATH"):
            self.assertIn(k, env)
        self.assertFalse([k for k in env if k.startswith("MIAOMORY_") and k != "MIAOMORY_INTERNAL"])
        # auth_env=inherit：给只用 API key 或云厂商的用户
        self.model(auth_env="inherit").complete("你为一位助理写今晚的复盘。", "x", task="nightly")
        env = self.logs()[-1]["env"]
        for k in ("ANTHROPIC_API_KEY", "ANTHROPIC_BASE_URL", "AWS_PROFILE"):
            self.assertIn(k, env)
        self.assertNotIn("ANTHROPIC_AUTH_TOKEN", env)
        self.assertNotIn("CLAUDECODE", env)

    def test_effort_overrides_user_default(self):
        os.environ["CLAUDE_CODE_EFFORT_LEVEL"] = "xhigh"
        self.model(effort="medium").complete("你为一位助理写今晚的复盘。", "x", task="nightly")
        x = self.logs()[-1]
        self.assertEqual(x["env"]["CLAUDE_CODE_EFFORT_LEVEL"], "medium")
        self.assertEqual(x["argv"][x["argv"].index("--effort") + 1], "medium")

    def test_worker_proxy_fallback(self):
        from unittest.mock import patch
        from miaomory_claude import settings
        from miaomory_claude.print_model import child_env
        cfg = settings.load()
        cfg["claude"]["https_proxy"] = "http://localhost:8123"
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(child_env(cfg, "low")["HTTPS_PROXY"], cfg["claude"]["https_proxy"])
            os.environ["HTTPS_PROXY"] = "http://localhost:8124"
            self.assertEqual(child_env(cfg, "low")["HTTPS_PROXY"], os.environ["HTTPS_PROXY"])


# ==================================================================== 能力缓存
class Caps(EnvCase):
    def test_missing_safe_mode(self):
        self.fake(drop_flags=["--safe-mode"])
        self.model().complete("你为一位助理写今晚的复盘。", "x", task="nightly")
        a = self.logs()[-1]["argv"]
        self.assertNotIn("--safe-mode", a)
        self.assertIn("--setting-sources", a)

    def test_no_isolation_flag_no_call(self):
        from miaomory.model import ModelTransientError
        self.fake(drop_flags=["--safe-mode", "--setting-sources"])
        with self.assertRaises(ModelTransientError) as cm:
            self.model().complete("你为一位助理写今晚的复盘。", "x", task="nightly")
        self.assertEqual(cm.exception.kind, "unavailable")
        self.assertEqual(self.logs(), [])

    def test_rejected_optional_flag(self):
        self.fake(reject=["--disable-slash-commands"])
        m = self.model()
        m.complete("你为一位助理写今晚的复盘。", "x", task="nightly")
        self.assertEqual(m.calls, 2)  # 第一次被拒（假 claude 在解析参数时就退出了），去掉后重试成功
        self.assertNotIn("--disable-slash-commands", self.logs()[-1]["argv"])
        caps = json.load(open(os.path.join(self.home, "cache", "claude_caps.json"), encoding="utf-8"))[FAKE]
        self.assertIn("--disable-slash-commands", caps["rejected"])
        m.complete("你为一位助理写今晚的复盘。", "y", task="nightly")
        self.assertEqual(m.calls, 3)  # 记住了：第二次调用不再传，一次就成
        self.assertNotIn("--disable-slash-commands", self.logs()[-1]["argv"])

    def test_strict_mcp_and_prompt_file_fallbacks(self):
        self.fake(reject=["--strict-mcp-config", "--system-prompt-file"])
        self.model().complete("你为一位助理写今晚的复盘。C", "x", task="nightly")
        a = self.logs()[-1]["argv"]
        self.assertNotIn("--strict-mcp-config", a)
        self.assertEqual(a[a.index("--disallowedTools") + 1], "mcp__*")
        self.assertEqual(a[a.index("--system-prompt") + 1], "你为一位助理写今晚的复盘。C")
        self.assertEqual(self.logs()[-1]["task"], "nightly")

    def test_required_flag_rejected(self):
        from miaomory.model import ModelTransientError
        self.fake(reject=["--output-format"])
        with self.assertRaises(ModelTransientError) as cm:
            self.model().complete("你为一位助理写今晚的复盘。", "x", task="nightly")
        self.assertEqual(cm.exception.kind, "unavailable")


# ==================================================================== 失败分类
class Failures(EnvCase):
    def test_classify_table(self):
        from miaomory_claude.print_model import ClaudePrintModel as C
        cases = {
            "error: unknown option '--safe-mode'": "flag",
            "There's an issue with the selected model (x). It may not exist": "model",
            "claude-nope is not a recognized model id": "model",
            "Model claude-x-1 not found": "model",
            "Not logged in · Please run /login": "auth",
            "Login expired. Please run /login": "auth",
            "API Error: 401 {\"error\":\"invalid\"}": "auth",
            "You've hit your weekly limit · resets Mon": "quota",
            "Credit balance is too low": "quota",
            "Request rejected (429)": "rate_limit",
            "API Error: 529 Overloaded": "network",
            "API Error: Connection error.": "network",
            "Stream idle timeout": "network",
            "API Error: This request would violate our Usage Policy": "filter",
            "Prompt is too long": "too_long",
            "something odd happened": "unknown",
        }
        for blob, want in cases.items():
            self.assertEqual(C.classify(blob), want, blob)
        # 登录、额度绝不能被判成内容原因
        self.assertEqual(C.classify("Not logged in. Also unable to respond to this request"), "auth")
        self.assertEqual(C.classify("You've hit your session limit; Prompt is too long"), "quota")

    def _raises(self, mode, exc, kind, **extra):
        self.fake(mode, **extra)
        with self.assertRaises(exc) as cm:
            self.model().complete("你为一位助理写今晚的复盘。", "材料", task="nightly")
        self.assertEqual(cm.exception.kind, kind)
        return cm.exception

    def test_transient_and_content(self):
        from miaomory.model import ModelContentError, ModelTransientError
        from miaomory_claude import health
        self._raises("not_logged_in", ModelTransientError, "auth")
        self.assertEqual(self.logs(), [])  # auth status 先查出来了，没发起调用
        self.assertEqual(health.read()["state"], "auth")
        self._raises("limit", ModelTransientError, "quota")
        self.assertEqual(health.read()["state"], "quota")
        self._raises("offline", ModelTransientError, "network")
        self._raises("too_long", ModelContentError, "too_long")
        self.fake("")
        self.model().complete("你为一位助理写今晚的复盘。", "x", task="nightly")
        self.assertEqual(health.read()["state"], "ok")

    def test_probe_paths(self):
        from miaomory.model import ModelContentError, ModelTransientError
        from miaomory_claude import print_model as pm
        self.fake("block_marker")
        with self.assertRaises(ModelContentError):  # 认不出的失败，探路成功 → 内容原因
            self.model().complete("你为一位助理写今晚的复盘。", "这句里有【挡】", task="nightly")
        self.assertEqual(self.logs()[-1]["task"], "probe")
        self.fake("offline")
        orig = pm.ClaudePrintModel.__dict__["classify"]
        try:  # 认不出的失败，探路也失败 → 暂时性
            pm.ClaudePrintModel.classify = staticmethod(lambda blob: "unknown")
            with self.assertRaises(ModelTransientError) as cm:
                self.model().complete("你为一位助理写今晚的复盘。", "x", task="nightly")
            self.assertEqual(cm.exception.kind, "unavailable")
        finally:
            pm.ClaudePrintModel.classify = orig
        self.fake("garbage")  # 回答不是 JSON：原样交给引擎，引擎自己做 JSON 提取和三次重试
        self.assertEqual(self.model().complete("你为一位助理写今晚的复盘。", "x", task="nightly"), "这不是 JSON")

    def test_model_fallback(self):
        from miaomory.model import ModelTransientError
        self.fake(bad_models=["haiku"])
        self.model().complete("你为一位助理写今晚的复盘。", "x", task="nightly")
        a = [x["argv"] for x in self.logs()]
        self.assertEqual([x[x.index("--model") + 1] for x in a], ["haiku", "sonnet"])
        self.fake(bad_models=["haiku", "sonnet"])
        with self.assertRaises(ModelTransientError) as cm:
            self.model().complete("你为一位助理写今晚的复盘。", "x", task="nightly")
        self.assertEqual(cm.exception.kind, "unavailable")

    def test_tool_violation_counted(self):
        from miaomory_claude.print_model import ClaudePrintModel
        m = self.model()
        res = {"type": "result", "is_error": False, "num_turns": 3, "result": "{}", "permission_denials": [{"tool": "Bash"}]}
        orig = ClaudePrintModel._exec
        try:
            ClaudePrintModel._exec = lambda self, *a, **k: (0, json.dumps(res), "", 0.1)
            self.assertEqual(m.complete("s", "u", task="book"), "{}")
        finally:
            ClaudePrintModel._exec = orig
        self.assertEqual(m.tool_violations, 1)


# ==================================================================== 模型设置、配置共用
class Settings(EnvCase):
    def test_change_model(self):
        from miaomory_claude import settings
        for m in ("haiku", "sonnet", "opus", "fable", "claude-haiku-5-5"):
            ok, text = settings.change_model(m, None)
            self.assertTrue(ok, m)
            self.assertEqual(settings.load()["claude"]["model"], m)
        before = open(settings.config_path(), "rb").read()
        for bad in ("gpt-6-luna", "default", "opus[1m]", "best", "rm -rf"):
            ok, text = settings.change_model(bad, None)
            self.assertFalse(ok, bad)
        ok, _ = settings.change_model(None, "xhigh")
        self.assertFalse(ok)
        self.assertEqual(open(settings.config_path(), "rb").read(), before)
        ok, text = settings.change_model(None, None)
        self.assertIn("可选模型", text)
        ok, text = settings.change_model("sonnet", "medium")
        self.assertIn("已改好", text)
        c = settings.load()["claude"]
        self.assertEqual((c["model"], c["effort"]), ("sonnet", "medium"))

    def test_worker_picks_up_new_setting(self):
        from miaomory_claude import settings, worker
        m = self.model()
        self.assertEqual((m.name, m.effort), ("haiku", "low"))
        settings.change_model("sonnet", "high")
        worker.refresh_model(m)
        self.assertEqual((m.name, m.effort), ("sonnet", "high"))
        m.complete("你为一位助理写今晚的复盘。", "x", task="nightly")
        a = self.logs()[-1]["argv"]
        self.assertEqual((a[a.index("--model") + 1], a[a.index("--effort") + 1]), ("sonnet", "high"))

    def test_shared_config_untouched(self):
        """一份 Codex 版写出的配置，经 Claude Code 版改模型之后，除了 claude 一节，其余逐字节不变。"""
        sys.path.insert(0, os.path.join(ROOT, "hosts", "codex"))
        from miaomory_claude import settings
        import miaomory_codex.settings as cs
        cs.load(write_default=True)
        cs.change_model("gpt-6.2-sol", "medium")
        p = settings.config_path()
        original = open(p, encoding="utf-8").read()
        settings.change_model("sonnet", "high")
        new = json.loads(open(p, encoding="utf-8").read())
        self.assertEqual(new.pop("claude"), {"model": "sonnet", "effort": "high"})
        self.assertEqual(json.dumps(new, ensure_ascii=False, indent=2), original)
        self.assertEqual(cs.load()["model"]["name"], "gpt-6.2-sol")  # Codex 版读到的还是自己的设置

    def test_no_default_written(self):
        from miaomory_claude import settings
        settings.load()
        self.assertFalse(os.path.exists(settings.config_path()))
        r = run_hook(self, "user-prompt-submit", {"session_id": "s", "prompt_id": "p1", "cwd": "/tmp", "prompt": "你好"})
        self.assertIsNotNone(r)
        self.assertFalse(os.path.exists(settings.config_path()))

    def test_find_claude(self):
        from miaomory_claude import settings
        os.environ.pop("MIAOMORY_CLAUDE_BIN")
        os.environ["PATH"] = "/nonexistent"
        os.environ["APPDATA"] = self.home
        os.environ["USERPROFILE"] = self.home
        old = settings.KNOWN_BINS
        try:
            settings.KNOWN_BINS = ()
            os.environ["CLAUDE_CODE_EXECPATH"] = FAKE  # 桌面版自带的那份，最后才用
            self.assertEqual(settings.claude_bin(settings.load()), FAKE)
            os.environ.pop("CLAUDE_CODE_EXECPATH")
            self.assertIsNone(settings.claude_bin(settings.load()))
        finally:
            settings.KNOWN_BINS = old


# ==================================================================== 钩子（子进程，和插件里一样的入口）
def hook_env(case, now="2026-11-23T10:00:00", **extra):
    env = {k: v for k, v in os.environ.items() if not k.startswith("MIAOMORY_")}
    env.update({"MIAOMORY_HOME": case.home, "MIAOMORY_NO_SPAWN": "1", "MIAOMORY_TEST_MODE": "1", "MIAOMORY_TEST_NOW": now,
                "MIAOMORY_CLAUDE_BIN": FAKE, "PYTHONPATH": os.pathsep.join([HOST, SRC])})
    env.update(extra)
    return env


def run_hook(case, event, data, raw=None, args=(), **extra):
    r = subprocess.run([sys.executable, "-m", "miaomory_claude", "hook", event, *args],
                       input=raw if raw is not None else json.dumps(data, ensure_ascii=False),
                       capture_output=True, text=True, env=hook_env(case, **extra), timeout=60, cwd=tempfile.gettempdir())
    case.assertEqual(r.returncode, 0, r.stderr)
    case.assertEqual(r.stderr, "")
    if r.stdout:
        case.assertEqual(r.stdout.count("\n"), 1)
        return json.loads(r.stdout)
    return None


class Hooks(EnvCase):
    def db(self):
        import sqlite3
        c = sqlite3.connect(os.path.join(self.home, "db", "miaomory.sqlite3"))
        c.row_factory = sqlite3.Row
        return c

    def msgs(self):
        p = os.path.join(self.home, "db", "miaomory.sqlite3")
        if not os.path.exists(p):
            return []
        return [dict(r) for r in self.db().execute("SELECT role, text, session_id, turn_id FROM messages ORDER BY seq")]

    def test_round_and_ids(self):
        o = run_hook(self, "user-prompt-submit", {"session_id": "abc", "prompt_id": "p1", "cwd": "/tmp", "prompt": "老周下周三来"})
        self.assertTrue(o["hookSpecificOutput"]["additionalContext"].startswith("<运行时上下文>\n"))
        self.assertIsNone(run_hook(self, "stop", {"session_id": "abc", "prompt_id": "p1", "cwd": "/tmp", "last_assistant_message": "好的"}))
        self.assertIsNone(run_hook(self, "stop", {"session_id": "abc", "prompt_id": "p1", "cwd": "/tmp", "last_assistant_message": "后台任务回来后又说一段"}))
        self.assertIsNone(run_hook(self, "stop", {"session_id": "abc", "prompt_id": "p1", "cwd": "/tmp", "last_assistant_message": "好的"}))
        m = self.msgs()
        self.assertEqual([(x["role"], x["text"]) for x in m], [("user", "老周下周三来"), ("assistant", "好的"), ("assistant", "后台任务回来后又说一段")])
        self.assertEqual({x["session_id"] for x in m}, {"claude:abc"})
        self.assertEqual({x["turn_id"] for x in m}, {"p1"})
        run_hook(self, "user-prompt-submit", {"session_id": "abc", "cwd": "/tmp", "prompt": "没有 prompt_id 的一句"})
        self.assertTrue(self.msgs()[-1]["turn_id"].startswith("auto-"))
        run_hook(self, "stop", {"session_id": "abc", "cwd": "/tmp", "last_assistant_message": "配到最近开着的那一轮"})
        self.assertEqual(self.msgs()[-1]["turn_id"], self.msgs()[-2]["turn_id"])

    def test_stop_without_user_message(self):
        tp = os.path.join(self.home, "t.jsonl")
        with open(tp, "w") as f:
            f.write(json.dumps({"type": "user", "promptId": "p9", "origin": {"kind": "task-notification"},
                                "message": {"content": "<task-notification>done</task-notification>"}}) + "\n")
        run_hook(self, "stop", {"session_id": "s", "prompt_id": "p9", "cwd": "/tmp", "transcript_path": tp, "last_assistant_message": "后台任务完成了"})
        run_hook(self, "stop", {"session_id": "s", "prompt_id": "p10", "cwd": "/tmp", "last_assistant_message": "定时唤醒"})
        self.assertEqual(self.msgs(), [])
        with open(tp, "a") as f:  # 会话记录里有这一轮用户写的话：补存，再存回复
            f.write(json.dumps({"type": "user", "promptId": "p11", "origin": {"kind": "human"}, "message": {"content": "用户的话"}}) + "\n")
        run_hook(self, "stop", {"session_id": "s", "prompt_id": "p11", "cwd": "/tmp", "transcript_path": tp, "last_assistant_message": "回复"})
        self.assertEqual([(x["role"], x["text"]) for x in self.msgs()], [("user", "用户的话"), ("assistant", "回复")])

    def test_self_trigger_guards(self):
        d = {"session_id": "x", "prompt_id": "p", "cwd": "/tmp", "prompt": "不该记"}
        self.assertIsNone(run_hook(self, "user-prompt-submit", d, MIAOMORY_INTERNAL="1"))
        os.makedirs(os.path.join(self.home, "run", "exec-cwd"), exist_ok=True)
        self.assertIsNone(run_hook(self, "user-prompt-submit", {**d, "cwd": os.path.join(self.home, "run", "exec-cwd")}))
        self.assertIsNone(run_hook(self, "user-prompt-submit", d, MIAOMORY_DISABLE="1"))
        self.write_cfg({"capture": {"exclude_cwd": ["/tmp"]}})
        self.assertIsNone(run_hook(self, "user-prompt-submit", d))
        self.write_cfg({"enabled": False})
        self.assertIsNone(run_hook(self, "session-start", {"session_id": "x", "source": "startup", "cwd": "/"}, args=("--part", "1", "--of", "12")))
        self.assertEqual(self.msgs(), [])

    def test_bad_input(self):
        for ev in ("session-start", "user-prompt-submit", "stop"):
            self.assertIsNone(run_hook(self, ev, None, raw="\x00乱码{{{"))
            self.assertIsNone(run_hook(self, ev, None, raw=""))
            self.assertIsNone(run_hook(self, ev, None, raw="[1,2]"))
        self.assertIsNone(run_hook(self, "user-prompt-submit", {"session_id": "s", "prompt": "   "}))
        self.assertEqual(self.msgs(), [])

    def test_filters(self):
        ignored = ["<task-notification><task-id>1</task-id></task-notification>", "<system-reminder>后台</system-reminder>",
                   "<local-command-stdout>ok</local-command-stdout>", "<local-command-caveat>x</local-command-caveat>",
                   "/miaomory:open", "[Miaomory 快捷指令]\n用户想自己查看记忆文件", "<teammate-message from=a>hi</teammate-message>",
                   "<peer-message>hi</peer-message>", '<channel source="telegram" chat_id="1">你好</channel>',
                   "<command-name>/miaomory:status</command-name>",
                   '<agent-message from="ad24b14e407cc9ce3">\n[Subagent hand-back] The text below is the final report</agent-message>',
                   "[SYSTEM NOTIFICATION - NOT USER INPUT]\nThis is an automated background-task event, NOT a message from the user.\n<task-notification>x</task-notification>",
                   "<side-sessions-event>a session ended a turn</side-sessions-event>", "<ci-monitor-event>CI failed</ci-monitor-event>",
                   '<system-reminder id="ce7accdbfe5d8967">\nAnother Claude session sent a message\n</system-reminder>']
        for i, p in enumerate(ignored):
            self.assertIsNone(run_hook(self, "user-prompt-submit", {"session_id": "f", "prompt_id": f"i{i}", "cwd": "/tmp", "prompt": p}), p)
            run_hook(self, "stop", {"session_id": "f", "prompt_id": f"i{i}", "cwd": "/tmp", "last_assistant_message": "回复不该存"})
        self.assertEqual(self.msgs(), [])
        kept = {"<pasted_content id=1>粘贴的内容</pasted_content> 帮我看看": "<pasted_content id=1>粘贴的内容</pasted_content> 帮我看看",
                "/review 这个文件": "/review 这个文件", "<odd>认不出的</odd>": "<odd>认不出的</odd>",
                "前面的话<system-reminder>系统说明</system-reminder>后面的话": "前面的话后面的话",
                "<artifact-content-authored-by-others/>\n用户的话": "用户的话",
                "<system-reminder>说明</system-reminder>\n用户写在后面的话": "用户写在后面的话",
                '<system-reminder id="abc">带属性的说明</system-reminder>\n后面是用户的话': "后面是用户的话",
                "[备忘] 用户自己用方括号开头的话": "[备忘] 用户自己用方括号开头的话"}
        for i, (p, want) in enumerate(kept.items()):
            run_hook(self, "user-prompt-submit", {"session_id": "k", "prompt_id": f"k{i}", "cwd": "/tmp", "prompt": p})
            self.assertEqual(self.msgs()[-1]["text"], want)
        log = open(os.path.join(self.home, "logs", "hooks.log"), encoding="utf-8").read()
        self.assertIn("ignored task_notification", log)
        self.assertIn("ignored channel", log)
        for p in ignored:  # 日志里没有正文
            self.assertNotIn("你好", log)
            self.assertNotIn("后台</system", log)

    def test_artifact_comment_keeps_only_the_comment(self):
        """桌面版转来的网页评论：只留评论和一句背景，两千多字的英文外壳不记（2026-11-24 实测的格式）。"""
        shell = ("[Artifact comment sent to Claude]\nArtifact: https://claude.ai/code/artifact/x\nComment thread: t1\nSent to Claude at: 2026-01-01T00:00:00Z\n\n"
                 "I sent you this comment from the artifact's comment thread. " + "Please handle it in this session. " * 40 + "\n\n"
                 + "<artifact-content-authored-by-others/>\n\n=== BEGIN ARTIFACT COMMENT 0f1e2d3c4b5a6978 ===\n> 这一步具体怎么做？写清楚\n> 第二行也是我写的\n"
                 "=== END ARTIFACT COMMENT 0f1e2d3c4b5a6978 ===\n\nThe comment is anchored to the part of the artifact described below.\n"
                 '<comment-anchor-context source="artifact content: entry document">\nLocation: 第三节 示例\n'
                 "Selected text: 先把旧的挪走，再写新的\nElement: li\nElement path: #overview &gt; div\n</comment-anchor-context>\n\n"
                 + "Answer this comment in its thread, not here. " * 30)
        o = run_hook(self, "user-prompt-submit", {"session_id": "ac", "prompt_id": "a1", "cwd": "/tmp", "prompt": shell})
        self.assertEqual(self.msgs()[-1]["text"], "这一步具体怎么做？写清楚\n第二行也是我写的\n（对网页的评论；位置：第三节 示例；选中的内容：「先把旧的挪走，再写新的」）")
        self.assertNotIn("Answer in English", o["hookSpecificOutput"]["additionalContext"])  # 不再被当成英文提问
        from miaomory_claude.prompt_clean import artifact_comment, clean_prompt
        self.assertIsNone(artifact_comment("[Artifact comment sent to Claude]\n没有评论块"))  # 认不出就原样记
        self.assertEqual(clean_prompt("[Artifact comment sent to Claude]\n没有评论块"), "[Artifact comment sent to Claude]\n没有评论块")
        two = ("[Artifact comment sent to Claude]\n=== BEGIN ARTIFACT COMMENT a1 ===\n> 第一条\n=== END ARTIFACT COMMENT a1 ===\n"
               "=== BEGIN ARTIFACT COMMENT b2 ===\n> 第二条\n=== END ARTIFACT COMMENT b2 ===\n")
        self.assertEqual(artifact_comment(two), "第一条\n\n第二条\n（对网页的评论）")
        self.assertIsNone(artifact_comment("我在聊 [Artifact comment sent to Claude] 这个格式"))  # 不是开头就不动

    def test_session_start_output(self):
        o = run_hook(self, "session-start", {"session_id": "s1", "source": "startup", "cwd": "/tmp"}, args=("--part", "1", "--of", "12"))
        ctx = o["hookSpecificOutput"]["additionalContext"]
        self.assertTrue(ctx.startswith("[miaomory-context v1 gen="))
        self.assertIn("# 常驻上下文", ctx)
        self.assertIn("mcp__plugin_miaomory_miaomory__remember", ctx)
        self.assertIn("auto memory", ctx)
        self.assertIn("第一次见面", ctx)  # 还不知道称呼：问一句
        self.assertNotIn("systemMessage", o)
        o2 = run_hook(self, "session-start", {"session_id": "s2", "source": "startup", "cwd": "/tmp"}, args=("--part", "1", "--of", "12"),
                      now="2026-11-23T12:00:00")
        self.assertNotIn("第一次见面", o2["hookSpecificOutput"]["additionalContext"])  # 24 小时内只问一次

    def test_health_notice(self):
        from miaomory_claude import health
        args = ("--part", "1", "--of", "12")
        t0 = datetime(2026, 11, 23, 10, 0)
        os.environ["MIAOMORY_TEST_MODE"] = "1"
        os.environ["MIAOMORY_TEST_NOW"] = t0.isoformat()
        health.mark("auth")
        o = run_hook(self, "session-start", {"session_id": "h1", "source": "startup", "cwd": "/tmp"}, args=args, now=(t0 + timedelta(minutes=10)).isoformat())
        self.assertNotIn("systemMessage", o)  # 不到 30 分钟
        o = run_hook(self, "session-start", {"session_id": "h2", "source": "startup", "cwd": "/tmp"}, args=args, now=(t0 + timedelta(minutes=31)).isoformat())
        self.assertIn("claude auth login", o["systemMessage"])
        o = run_hook(self, "session-start", {"session_id": "h3", "source": "startup", "cwd": "/tmp"}, args=args, now=(t0 + timedelta(hours=2)).isoformat())
        self.assertNotIn("systemMessage", o)  # 24 小时内第二次不带
        o = run_hook(self, "session-start", {"session_id": "h4", "source": "startup", "cwd": "/tmp"}, args=("--part", "2", "--of", "12"),
                     now=(t0 + timedelta(hours=30)).isoformat())
        self.assertIsNone(o)  # 只有第 1 片带
        self.write_cfg({"inject": {"health_notice": False}})
        o = run_hook(self, "session-start", {"session_id": "h5", "source": "startup", "cwd": "/tmp"}, args=args, now=(t0 + timedelta(hours=60)).isoformat())
        self.assertNotIn("systemMessage", o)
        os.environ["MIAOMORY_TEST_NOW"] = (t0 + timedelta(hours=61)).isoformat()
        health.mark("ok")
        self.write_cfg({})
        o = run_hook(self, "session-start", {"session_id": "h6", "source": "startup", "cwd": "/tmp"}, args=args, now=(t0 + timedelta(hours=90)).isoformat())
        self.assertNotIn("systemMessage", o)


# ==================================================================== MCP
def mcp(case, calls, **extra):
    msgs = [{"jsonrpc": "2.0", "id": 0, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"}, {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}]
    msgs += [{"jsonrpc": "2.0", "id": i + 2, "method": "tools/call", "params": {"name": n, "arguments": a}} for i, (n, a) in enumerate(calls)]
    r = subprocess.run([sys.executable, "-m", "miaomory_claude", "mcp"], input="\n".join(json.dumps(m, ensure_ascii=False) for m in msgs) + "\n",
                       capture_output=True, text=True, env=hook_env(case, **extra), timeout=60, cwd=tempfile.gettempdir())
    out = sorted((json.loads(l) for l in r.stdout.strip().split("\n") if l.strip()), key=lambda o: o["id"])
    case.assertEqual(len(out), len(calls) + 2, r.stdout + r.stderr)
    return out


class Mcp(EnvCase):
    def test_tools(self):
        out = mcp(self, [])
        self.assertIn("memory_status", out[0]["result"]["instructions"])
        tools = {t["name"]: t for t in out[1]["result"]["tools"]}
        self.assertEqual(sorted(tools), sorted(["memory_search", "memory_get", "remember", "forget", "memory_explain", "memory_settings",
                                                "memory_open_folder", "memory_status"]))
        for n in ("memory_search", "memory_get", "memory_explain", "memory_status"):
            self.assertEqual(tools[n]["annotations"], {"readOnlyHint": True})
        for n in ("remember", "forget", "memory_settings", "memory_open_folder"):
            self.assertEqual(tools[n]["annotations"], {"readOnlyHint": False, "destructiveHint": False})
        self.assertIn("haiku", tools["memory_settings"]["inputSchema"]["properties"]["model"]["description"])
        out = mcp(self, [], MIAOMORY_INTERNAL="1")
        self.assertEqual(out[1]["result"]["tools"], [])

    def test_status_has_no_text(self):
        run_hook(self, "user-prompt-submit", {"session_id": "s", "prompt_id": "p1", "cwd": "/tmp", "prompt": "暗号ZEBRA-9431 我的秘密计划"})
        run_hook(self, "stop", {"session_id": "s", "prompt_id": "p1", "cwd": "/tmp", "last_assistant_message": "回复里的暗号OKAPI-77"})
        out = mcp(self, [("memory_status", {}), ("memory_settings", {"model": "opus"}), ("memory_settings", {"model": "gpt-5"})])
        st = out[2]["result"]["content"][0]["text"]
        self.assertIn("2 条", st)
        self.assertIn("haiku", st)
        for w in ("ZEBRA", "OKAPI", "秘密计划"):
            self.assertNotIn(w, st)
        self.assertIn("已改好", out[3]["result"]["content"][0]["text"])
        self.assertIn("没有改动", out[4]["result"]["content"][0]["text"])

    def test_open_folder(self):
        rec = os.path.join(self.home, "opened.txt")
        opener = os.path.join(self.home, "open_test.py")
        with open(opener, "w", encoding="utf-8", newline="\n") as f:
            f.write(f"#!/usr/bin/env python3\nimport sys\nfrom pathlib import Path\nPath({rec!r}).write_text(sys.argv[1])\n")
        os.chmod(opener, 0o755)
        out = mcp(self, [("memory_open_folder", {})], MIAOMORY_OPEN_CMD=opener)
        self.assertIn("已经在文件管理器中打开", out[2]["result"]["content"][0]["text"])
        got = ""
        for _ in range(200):  # 打开文件夹的命令是分离启动的，等它写完
            if os.path.exists(rec):
                with open(rec) as f:
                    got = f.read().strip()
                if got:
                    break
            time.sleep(0.05)
        self.assertEqual(got, os.path.join(self.home, "memory"))


# ==================================================================== 后台进程
class Worker(EnvCase):
    def test_lock_held_by_other_side(self):
        from miaomory_claude import settings, spawn
        p = spawn.lock_path()
        os.makedirs(os.path.dirname(p), exist_ok=True)
        holder = subprocess.Popen([sys.executable, "-c", f"import os,sys,time; sys.path.insert(0, {os.path.join(ROOT, 'src')!r}); from miaomory.oscompat import try_lock; fd=os.open({p!r}, os.O_RDWR|os.O_CREAT); "
                                   "assert try_lock(fd); print('ok', flush=True); time.sleep(30)"], stdout=subprocess.PIPE, text=True)
        try:
            holder.stdout.readline()
            self.assertTrue(spawn.worker_running())
            os.environ.pop("MIAOMORY_NO_SPAWN")
            self.assertFalse(spawn.ensure_worker())
            self.assertEqual(settings.who_is_working()[0], "other")
            self.assertIn("Codex 那边", settings.working_line())
            from miaomory_claude.worker import run
            self.assertEqual(run(once=True), 0)  # 拿不到锁：直接退出
            self.assertFalse(os.path.exists(settings.worker_info_path()))
            ok, text = settings.change_model("sonnet", None)
            self.assertIn("Codex 那边", text)
        finally:
            holder.kill()
            holder.wait()

    def test_gateway_model_names(self):
        from miaomory_claude import settings
        ok, text = settings.change_model("GLM-5.3-Flash", None)
        self.assertFalse(ok)  # 没打开网关：只认 Claude 的模型
        self.assertIn("--claude-model", text)
        ok, _ = settings.change_model("Haiku", None)
        self.assertTrue(ok)
        self.assertEqual(settings.load()["claude"]["model"], "haiku")  # 别名统一小写
        settings.set_keys({"claude.load_user_settings": True})
        ok, text = settings.change_model("GLM-5.3-Flash", "low")
        self.assertTrue(ok, text)
        self.assertEqual(settings.load()["claude"]["model"], "GLM-5.3-Flash")  # 网关的模型名保留原样
        self.assertIn("模型网关", settings.describe_model(settings.load()))
        self.assertFalse(settings.valid_model("bad name with spaces"))

    def test_worker_info_written_and_removed(self):
        from miaomory_claude import settings
        from miaomory_claude import worker
        seen = {}
        orig = worker.refresh_model

        def spy(model):
            orig(model)
            with open(settings.worker_info_path(), encoding="utf-8") as f:
                seen.update(json.load(f))
            seen["who"] = settings.who_is_working()[0]
        worker.refresh_model = spy
        try:
            self.assertEqual(worker.run(once=True), 0)
        finally:
            worker.refresh_model = orig
        self.assertEqual((seen["host"], seen["model"], seen["effort"], seen["pid"], seen["who"]), ("claude", "haiku", "low", os.getpid(), "claude"))
        self.assertFalse(os.path.exists(settings.worker_info_path()))

    def test_custom_auth_blocks(self):
        from miaomory_claude import settings, worker
        with open(os.path.join(os.environ["CLAUDE_CONFIG_DIR"], "settings.json"), "w") as f:
            json.dump({"apiKeyHelper": "/usr/local/bin/get-key"}, f)
        self.assertTrue(worker.blocked(settings.load()))
        settings.set_keys({"claude.load_user_settings": True})
        self.assertFalse(worker.blocked(settings.load()))
        with open(os.path.join(os.environ["CLAUDE_CONFIG_DIR"], "settings.json"), "w") as f:
            json.dump({"effortLevel": "xhigh", "env": {"FOO": "1"}}, f)
        settings.set_keys({"claude.load_user_settings": False})
        self.assertFalse(worker.blocked(settings.load()))


# ==================================================================== 打包、不联网
class Build(unittest.TestCase):
    def setUp(self):
        sys.path.insert(0, os.path.join(ROOT, "scripts"))
        import build_claude_plugin as b
        self.b = b
        self.tmp = tempfile.mkdtemp(prefix="miaomory-claude-build-")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_build_and_breakages(self):
        out = self.b.build(os.path.join(self.tmp, "p"))
        hj = json.load(open(os.path.join(out, "hooks", "hooks.json"), encoding="utf-8"))
        self.assertEqual(len(hj["hooks"]["SessionStart"][0]["hooks"]), 12)
        self.assertEqual(hj["hooks"]["SessionStart"][0]["matcher"], "startup|resume|clear|compact|fork")
        self.assertTrue(all(h["timeout"] == 15 for h in hj["hooks"]["SessionStart"][0]["hooks"]))
        self.assertNotIn("MIAOMORY_HOME", json.dumps(hj))

        def broken(fn):
            p = self.b.build(os.path.join(self.tmp, "q"), check=False)
            fn(p)
            with self.assertRaises(SystemExit):
                self.b.selfcheck(p)

        def edit_json(rel, f):
            def go(p):
                path = os.path.join(p, rel)
                d = json.load(open(path, encoding="utf-8"))
                f(d)
                json.dump(d, open(path, "w", encoding="utf-8"))
            return go
        broken(edit_json(".claude-plugin/plugin.json", lambda d: d.update(version="9.9.9")))
        broken(edit_json("hooks/hooks.json", lambda d: d["hooks"]["SessionStart"][0]["hooks"].pop()))
        broken(edit_json("hooks/hooks.json", lambda d: d["hooks"]["Stop"][0]["hooks"][0].update(command="python3 ${CLAUDE_PLUGIN_ROOT}/hooks/stop_save_reply.py")))
        broken(lambda p: os.remove(os.path.join(p, "hooks", "stop_save_reply.py")))
        broken(lambda p: open(os.path.join(p, "assets", "miaomory.png"), "ab").write(b"x"))
        broken(lambda p: open(os.path.join(p, "skills", "open", "SKILL.md"), "w").write("---\ndescription: x\n---\n[Miaomory 快捷指令]\n"))
        broken(lambda p: open(os.path.join(p, "skills", "me", "SKILL.md"), "w").write("---\ndescription: x\ndisable-model-invocation: true\n---\n别的开头\n"))
        broken(lambda p: os.makedirs(os.path.join(p, "bin")))
        broken(lambda p: open(os.path.join(p, "CLAUDE.md"), "w").write("x"))
        broken(lambda p: open(os.path.join(p, "lib", "miaomory_claude", "net.py"), "w").write("import socket\n"))

    def test_trial_home(self):
        trial = os.path.join(self.tmp, "trial-data")
        out = self.b.build(os.path.join(self.tmp, "t"), trial_home=trial)
        hj = json.load(open(os.path.join(out, "hooks", "hooks.json"), encoding="utf-8"))
        for items in hj["hooks"].values():
            for h in items[0]["hooks"]:
                self.assertTrue(h["command"].startswith(f'MIAOMORY_HOME={self.b.shlex.quote(trial)} {self.b.HOOK_PYTHON} "${{CLAUDE_PLUGIN_ROOT}}/'))
        mj = json.load(open(os.path.join(out, ".mcp.json"), encoding="utf-8"))
        self.assertEqual(mj["mcpServers"]["miaomory"]["env"], {"MIAOMORY_HOME": trial})

    def test_no_network_imports(self):
        bad = ("import socket", "import urllib", "from urllib", "import http.client", "from http", "import requests", "import ssl")
        for dp, _, fs in os.walk(os.path.join(HOST, "miaomory_claude")):
            for f in fs:
                if f.endswith(".py"):
                    txt = open(os.path.join(dp, f), encoding="utf-8").read()
                    for b in bad:
                        self.assertNotIn(b, txt, f"{f}: {b}")


if __name__ == "__main__":
    unittest.main()
