"""Codex 适配层的单元测试（docs/DESIGN.md 7.2「适配层」各组）。不调真实 codex：用 tests/smoke/fake_codex。"""
import json
import os
import subprocess
import sys
import unittest

from tests.support.paths import HOST, ROOT, SRC, tmp_home

FAKE = os.path.join(ROOT, "tests", "smoke", "fake_codex")


class EnvCase(unittest.TestCase):
    def setUp(self):
        self._env = dict(os.environ)
        self.home = tmp_home()
        os.environ["MIAOMORY_HOME"] = self.home
        os.environ["MIAOMORY_CODEX_BIN"] = FAKE
        os.environ["MIAOMORY_NO_SPAWN"] = "1"
        os.environ["CODEX_HOME"] = os.path.join(self.home, "codex-home")  # 不读真实的 ~/.codex
        os.environ["FAKE_CODEX_LOG"] = os.path.join(self.home, "fakelog")
        for k in ("MIAOMORY_INTERNAL", "MIAOMORY_DISABLE", "FAKE_CODEX_MODE"):
            os.environ.pop(k, None)
        self.mode("")

    def mode(self, m):
        json.dump({"log": os.path.join(self.home, "fakelog"), "mode": m}, open(os.path.join(self.home, "fake_codex.json"), "w"))

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self._env)

    def logs(self):
        d = os.environ["FAKE_CODEX_LOG"]
        return [json.load(open(os.path.join(d, f), encoding="utf-8")) for f in sorted(os.listdir(d)) if f.endswith(".json")] if os.path.isdir(d) else []


class ExecModel(EnvCase):
    def model(self, **over):
        from miaomory_codex import settings
        from miaomory_codex.exec_model import CodexExecModel
        cfg = settings.load()
        for k, v in over.items():
            a, b = k.split("__")
            cfg[a][b] = v
        return CodexExecModel(cfg)

    def test_args_and_env(self):
        from miaomory_codex.exec_model import toml_unescape
        from miaomory.core.newmem_opt import OptMemory
        m = self.model()
        system = OptMemory.REL2
        out = m.complete(system, "今天是 2026-11-21。\n\n新事实：\n- [people] 老周：下周三来（2026-11-21）", task="relationships")
        self.assertIn("pages", json.loads(out))
        log = [x for x in self.logs() if x["task"] == "relationships"][-1]
        a = log["argv"]
        for want in ("exec", "--ephemeral", "--skip-git-repo-check", "--ignore-user-config", "--ignore-rules", "--json", "-"):
            self.assertIn(want, a)
        self.assertEqual(a[a.index("-s") + 1], "read-only")
        self.assertEqual(a[a.index("-m") + 1], "gpt-6-luna")
        self.assertIn('model_reasoning_effort="low"', a)
        self.assertIn("notify=[]", a)
        self.assertIn("project_doc_max_bytes=0", a)
        dis = [a[i + 1] for i, x in enumerate(a) if x == "--disable"]
        for f in ("hooks", "plugins", "apps", "shell_tool", "memories"):
            self.assertIn(f, dis)
        self.assertEqual(log["system"], system)
        self.assertEqual(log["env"].get("MIAOMORY_INTERNAL"), "1")
        allowed = {"HOME", "PATH", "USER", "LOGNAME", "LANG", "TMPDIR", "SHELL", "TZ", "CODEX_HOME", "CODEX_SQLITE_HOME",
                   "CODEX_CA_CERTIFICATE", "SSL_CERT_FILE", "CODEX_API_KEY", "CODEX_ACCESS_TOKEN", "MIAOMORY_INTERNAL"}
        from miaomory.oscompat import platform_env_keep
        allowed.update(platform_env_keep())
        for k in log["env"]:
            if k in ("__CF_USER_TEXT_ENCODING", "PWD", "SHLVL", "_", "OLDPWD"):  # 系统或解释器自己加的
                continue
            self.assertTrue(k in allowed or k.startswith(("LC_", "OPENAI_")) or k.endswith(("_PROXY", "_proxy")), k)
        self.assertNotIn("FAKE_CODEX_LOG", log["env"])  # 白名单之外的不传
        self.assertTrue(log["cwd"].endswith(os.path.join("run", "exec-cwd")))
        self.assertNotIn("老周", " ".join(a))  # 用户内容只走标准输入
        self.assertIn("老周", log["stdin"])

    def test_unknown_features_filtered(self):
        from miaomory_codex import settings
        cfg = settings.load()
        cfg["codex"]["disable_features"] = cfg["codex"]["disable_features"] + ["no_such_feature", "codex_git_commit"]
        from miaomory_codex.exec_model import CodexExecModel
        m = CodexExecModel(cfg)
        m.complete("你为用户生活和工作中的人、群体、组织和项目各维护一页档案。", "新事实：\n", task="relationships")
        a = self.logs()[-1]["argv"]
        dis = [a[i + 1] for i, x in enumerate(a) if x == "--disable"]
        self.assertNotIn("no_such_feature", dis)
        self.assertNotIn("codex_git_commit", dis)  # 本机标成 removed 的也不传

    def test_schema_mode_and_drop_nulls(self):
        m = self.model(model__output_mode="schema")
        m.complete("用户要求助理忘掉一件事。", "要忘掉的事：x\n\n已核实的记忆条目：\n（无）", task="forget")
        a = self.logs()[-1]["argv"]
        sp = a[a.index("--output-schema") + 1]
        self.assertTrue(sp.endswith(os.path.join("schemas", "forget.json")))
        sch = json.load(open(sp, encoding="utf-8"))
        self.assertEqual(sorted(sch["required"]), ["claims", "lines", "pages"])
        from miaomory.model import drop_nulls
        self.assertEqual(drop_nulls({"a": None, "b": [{"c": None, "d": 1}], "e": {"f": None}}), {"b": [{"d": 1}], "e": {}})

    def test_all_schemas_strict(self):
        d = os.path.join(HOST, "miaomory_codex", "schemas")

        def check(node, path):
            if isinstance(node, dict):
                if node.get("type") == "object" or (isinstance(node.get("type"), list) and "object" in node["type"]):
                    self.assertFalse(node.get("additionalProperties", True), path)
                    self.assertEqual(sorted(node.get("required", [])), sorted(node.get("properties", {})), path)
                for k, v in node.items():
                    check(v, f"{path}.{k}")
            elif isinstance(node, list):
                for i, v in enumerate(node):
                    check(v, f"{path}[{i}]")
        for f in os.listdir(d):
            check(json.load(open(os.path.join(d, f), encoding="utf-8")), f)

    def test_toml_roundtrip(self):
        from miaomory_codex.exec_model import toml_string, toml_unescape
        for s in ['普通中文', 'a "quote" and \\ backslash', "多行\n第二行\t制表", "表情 😀 和 \x01 控制字符", ""]:
            enc = toml_string(s)
            self.assertNotIn("\n", enc)
            self.assertEqual(toml_unescape(enc), s)
        self.assertNotIn("\\ud83d", toml_string("😀"))  # 不能写成代理项

    def test_failure_classes(self):
        from miaomory.model import ModelContentError, ModelTransientError
        m = self.model()
        self.mode("offline")
        with self.assertRaises(ModelTransientError):
            m.complete("你为一位助理写今晚的复盘", "x", task="nightly")
        self.mode("block_marker")
        m2 = self.model()
        with self.assertRaises(ModelContentError) as cm:
            m2.complete("你为一位助理写今晚的复盘", "这里有【挡】", task="nightly")
        self.assertEqual(cm.exception.kind, "filter")
        probes = [x for x in self.logs() if x["task"] == "probe"]
        self.assertEqual(len(probes), 1)
        with self.assertRaises(ModelContentError):  # 探路结果缓存 60 秒
            m2.complete("你为一位助理写今晚的复盘", "又一段【挡】", task="nightly")
        self.assertEqual(len([x for x in self.logs() if x["task"] == "probe"]), 1)
        self.mode("garbage")
        self.assertEqual(self.model().complete("你为一位助理写今晚的复盘", "x", task="nightly"), "这不是 JSON")

    def test_timeout_kills(self):
        from miaomory.model import ModelTransientError
        self.mode("slow")
        m = self.model(model__call_timeout_sec=2)
        import time
        t0 = time.time()
        with self.assertRaises(ModelTransientError) as cm:
            m.complete("你为一位助理写今晚的复盘", "x", task="nightly")
        self.assertEqual(cm.exception.kind, "timeout")
        self.assertLess(time.time() - t0, 10)

    def test_missing_codex(self):
        from miaomory.model import ModelTransientError
        os.environ["MIAOMORY_CODEX_BIN"] = "/nonexistent/codex"
        os.environ["PATH"] = "/nonexistent"
        m = self.model()
        m.cfg["codex"]["bin"] = ""
        import miaomory_codex.settings as st
        saved = st.codex_bin
        st.codex_bin = lambda cfg: None
        try:
            with self.assertRaises(ModelTransientError):
                m.complete("x", "y", task="book")
        finally:
            st.codex_bin = saved


class ModelChoice(EnvCase):
    """用户在插件里选记忆用的模型：改配置之后，后台调用真的换成那个模型和推理强度。"""

    def cli(self, *args):
        env = dict(os.environ, PYTHONPATH=os.pathsep.join([SRC, HOST]))
        return subprocess.run([sys.executable, "-m", "miaomory_codex"] + list(args), capture_output=True, text=True, env=env, timeout=60)

    def test_switch_model(self):
        from miaomory_codex import settings
        self.assertEqual(settings.load()["model"]["name"], "luna")  # 默认：快、便宜的一档，自动用最新的 Luna
        self.assertEqual(settings.resolve_model("luna"), "gpt-6-luna")  # 读不到本机模型表时的型号
        self.assertEqual(settings.RECOMMENDED_MODELS, ["gpt-6-luna", "gpt-6.2-sol", "gpt-6.1-terra", "gpt-6.2-astra"])
        r = self.cli("config", "model.name", "gpt-6.2-sol")
        self.assertEqual(r.returncode, 0, r.stderr)
        r = self.cli("config", "model.reasoning_effort", "medium")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.cli("config", "model.reasoning_effort", "turbo").returncode, 2)  # 不在可选范围里的拒绝
        cfg = settings.load()
        self.assertEqual((cfg["model"]["name"], cfg["model"]["reasoning_effort"]), ("gpt-6.2-sol", "medium"))
        from miaomory_codex.exec_model import CodexExecModel
        CodexExecModel(cfg).complete("你为一位助理写今晚的复盘", "x", task="nightly")
        a = self.logs()[-1]["argv"]
        self.assertEqual(a[a.index("-m") + 1], "gpt-6.2-sol")
        self.assertIn('model_reasoning_effort="medium"', a)
        r = self.cli("config", "model.name", "my-own-model")  # 不在推荐列表里：提示一句，照样写入
        self.assertIn("不在推荐列表里", r.stderr)
        self.assertEqual(settings.load()["model"]["name"], "my-own-model")

    def test_fallback_when_model_rejected(self):
        """首选模型不被接受时，换备选模型再试。"""
        from miaomory_codex import settings
        from miaomory_codex import exec_model as em
        cfg = settings.load()
        m = em.CodexExecModel(cfg)
        seen = []
        real = m._run

        def run(model, system, user, task):
            seen.append(model)
            if model == "gpt-6-luna":
                raise em.ModelUnknown(model)
            return real(model, system, user, task)
        m._run = run
        m.complete("你为一位助理写今晚的复盘", "x", task="nightly")
        self.assertEqual(seen, ["gpt-6-luna", "gpt-6.2-sol"])


class ModelFamilies(EnvCase):
    """型号换代（2026-11-23 用户要求）：写家族名 luna 就自动用本机模型表里最新的 Luna；写死的型号下架了，先换同一家族最新的，再用备选。"""

    def cache(self, slugs, hidden=()):
        os.makedirs(os.environ["CODEX_HOME"], exist_ok=True)
        items = [{"slug": x} for x in slugs] + [{"slug": x, "visibility": "hide"} for x in hidden]
        json.dump({"models": items}, open(os.path.join(os.environ["CODEX_HOME"], "models_cache.json"), "w"))

    def test_resolve_newest(self):
        from miaomory_codex import settings
        self.assertEqual(settings.resolve_model("luna"), "gpt-6-luna")  # 没有模型表
        self.cache(["gpt-6-luna", "gpt-5.6-luna", "gpt-6.3-luna", "gpt-6.10-sol", "gpt-6.9-sol"], hidden=["gpt-7-luna"])
        self.assertEqual(settings.resolve_model("luna"), "gpt-6.3-luna")  # 版本号最大的可见型号；隐藏的不算
        self.assertEqual(settings.resolve_model("Luna"), "gpt-6.3-luna")
        self.assertEqual(settings.resolve_model("sol"), "gpt-6.10-sol")  # 按数字比，不按字面
        self.assertEqual(settings.resolve_model("gpt-5.6-luna"), "gpt-5.6-luna")  # 写死的型号原样用
        self.assertEqual(settings.family_of("gpt-6.1-terra"), "terra")
        self.assertIsNone(settings.family_of("my-own-model"))
        from miaomory_codex.exec_model import CodexExecModel
        CodexExecModel(settings.load()).complete("你为一位助理写今晚的复盘", "x", task="nightly")
        a = self.logs()[-1]["argv"]
        self.assertEqual(a[a.index("-m") + 1], "gpt-6.3-luna")

    def test_pinned_retired_prefers_same_family(self):
        from miaomory_codex import settings
        from miaomory_codex import exec_model as em
        self.cache(["gpt-6.1-luna", "gpt-6.2-sol"])
        settings.change_model("gpt-6.1-luna", None)
        cfg = settings.load()
        cfg["model"]["name"] = "gpt-6-luna"  # 用户以前固定的型号，现在模型表里已经没有了
        self.assertEqual(settings.model_candidates(cfg), ["gpt-6-luna", "gpt-6.1-luna", "gpt-6.2-sol"])
        m = em.CodexExecModel(cfg)
        seen, real = [], m._run

        def run(model, system, user, task):
            seen.append(model)
            if model == "gpt-6-luna":
                raise em.ModelUnknown(model)
            return real(model, system, user, task)
        m._run = run
        m.complete("你为一位助理写今晚的复盘", "x", task="nightly")
        self.assertEqual(seen, ["gpt-6-luna", "gpt-6.1-luna"])  # 先换同一家族最新的，没有跳到更贵的 Sol
        self.assertEqual(m.last_model, "gpt-6.1-luna")

    def test_aliases_in_settings(self):
        from miaomory_codex import settings
        self.cache(["gpt-6-luna", "gpt-6.2-sol"])
        ok, text = settings.change_model("Sol", "medium")
        self.assertTrue(ok)
        self.assertIn("sol（自动用最新的 Sol，现在是 gpt-6.2-sol）", text)
        cfg = settings.load()
        self.assertEqual(cfg["model"]["name"], "sol")
        self.assertNotIn("sol", cfg["model"]["fallback"])
        self.assertEqual(settings.model_candidates(cfg)[0], "gpt-6.2-sol")
        self.assertEqual(len(settings.model_candidates(cfg)), len(set(settings.model_candidates(cfg))))
        ok, text = settings.change_model("luna", None)
        self.assertEqual(settings.load()["model"]["name"], "luna")
        self.assertEqual(settings.load()["model"]["fallback"], ["sol"])
        view = settings.change_model(None, None)[1]
        self.assertIn("luna（快、便宜", view)
        self.assertIn("也可以写完整型号固定下来", view)


class Hooks(EnvCase):
    def hook(self, event, data, extra_env=None, raw=None):
        env = dict(os.environ)
        env.update(extra_env or {})
        env["PYTHONPATH"] = os.pathsep.join([SRC, HOST])
        r = subprocess.run([sys.executable, "-m", "miaomory_codex", "hook", event], input=raw if raw is not None else json.dumps(data),
                           capture_output=True, text=True, env=env, cwd=self.home, timeout=30)
        return r

    def count(self):
        from miaomory_codex import settings
        return settings.engine().db.count_messages()["total"]

    def test_outputs(self):
        r = self.hook("session-start", {"session_id": "s", "cwd": "/tmp", "source": "startup"})
        self.assertEqual(r.returncode, 0)
        out = json.loads(r.stdout)
        self.assertEqual(out["hookSpecificOutput"]["hookEventName"], "SessionStart")
        self.assertTrue(out["hookSpecificOutput"]["additionalContext"].startswith("# 常驻上下文"))
        self.assertEqual(r.stdout.count("\n"), 1)
        r = self.hook("user-prompt-submit", {"session_id": "s", "turn_id": "t1", "cwd": "/tmp", "prompt": "你好"})
        ctx = json.loads(r.stdout)["hookSpecificOutput"]["additionalContext"]
        self.assertTrue(ctx.startswith("<运行时上下文>\n[") and ctx.endswith("</运行时上下文>"))
        r = self.hook("stop", {"session_id": "s", "turn_id": "t1", "cwd": "/tmp", "last_assistant_message": "你好！"})
        self.assertEqual((r.returncode, r.stdout), (0, ""))
        self.assertEqual(self.count(), 2)
        r = self.hook("stop", {"session_id": "s", "turn_id": "t1", "cwd": "/tmp", "last_assistant_message": "你好！"})
        self.assertEqual(self.count(), 2)  # 重复触发只存一次

    def test_self_trigger_guards(self):
        from miaomory_codex import settings
        settings.engine().init_home()
        d = {"session_id": "s", "turn_id": "t", "cwd": "/tmp", "prompt": "不该被记下"}
        for env, data in (({"MIAOMORY_INTERNAL": "1"}, d), ({}, {**d, "cwd": os.path.join(self.home, "run", "exec-cwd")}),
                          ({"MIAOMORY_DISABLE": "1"}, d)):
            r = self.hook("user-prompt-submit", data, env)
            self.assertEqual((r.returncode, r.stdout), (0, ""))
        cfg = settings.load(write_default=True)
        cfg["capture"]["exclude_cwd"] = ["/private/secret*"]
        settings.save(cfg)
        r = self.hook("user-prompt-submit", {**d, "cwd": "/private/secret-project"})
        self.assertEqual((r.returncode, r.stdout), (0, ""))
        self.assertEqual(self.count(), 0)

    def test_bad_input(self):
        for ev, raw in (("user-prompt-submit", "\x00乱码{{{"), ("stop", "{}"), ("session-start", ""), ("stop", "[1,2]"), ("nonsense", "{}")):
            r = self.hook(ev, None, raw=raw)
            self.assertEqual(r.returncode, 0, ev)
            self.assertTrue(r.stdout == "" or json.loads(r.stdout), ev)

    def test_app_generated_requests_ignored(self):
        """Codex 桌面版「替用户想下一句话」这类请求不是用户写的：不存、不注入，这一轮的回复也不存。"""
        ask = "This is an app-generated request for a suggested next user message. The user did not write this message.\n\nYour suggestion ..."
        r = self.hook("user-prompt-submit", {"session_id": "s", "turn_id": "g1", "cwd": "/tmp", "prompt": ask})
        self.assertEqual((r.returncode, r.stdout), (0, ""))
        r = self.hook("stop", {"session_id": "s", "turn_id": "g1", "cwd": "/tmp", "last_assistant_message": "帮我看看测试为什么挂了"})
        self.assertEqual((r.returncode, r.stdout), (0, ""))
        self.assertEqual(self.count(), 0)
        self.hook("user-prompt-submit", {"session_id": "s", "turn_id": "t2", "cwd": "/tmp", "prompt": "正常的一句话"})
        self.hook("stop", {"session_id": "s", "turn_id": "t2", "cwd": "/tmp", "last_assistant_message": "好的"})
        self.assertEqual(self.count(), 2)

    def test_browser_comment_cleaned_before_saving(self):
        from tests.unit.test_prompt_clean import REGION
        self.hook("user-prompt-submit", {"session_id": "s", "turn_id": "b1", "cwd": "/tmp", "prompt": REGION})
        from miaomory_codex import settings
        msgs = settings.engine().db.messages()
        self.assertEqual(len(msgs), 1)
        self.assertTrue(msgs[0]["text"].startswith("这段讲猫为什么喜欢钻纸箱"))
        self.assertNotIn("Untrusted page evidence", msgs[0]["text"])

    def test_onboarding_names(self):
        """第一次见面：还不知道称呼时提醒主 Agent 问一句；24 小时内不重复；称呼都知道了就不再提醒。"""
        def start(now):
            r = self.hook("session-start", {"session_id": "s", "cwd": "/tmp", "source": "startup"},
                          {"MIAOMORY_TEST_MODE": "1", "MIAOMORY_TEST_NOW": now})
            return json.loads(r.stdout)["hookSpecificOutput"]["additionalContext"]
        c1 = start("2026-11-23T10:00:00")
        self.assertIn("# 第一次见面（宿主补充）", c1)
        self.assertIn("怎么称呼用户", c1)
        self.assertIn("我该怎么称呼你？也可以给我起个名字～", c1)
        self.assertIn("What should I call you? You can also give me a name.", c1)
        self.assertNotIn("第一次见面", start("2026-11-23T15:00:00"))  # 24 小时内不重复
        self.assertIn("第一次见面", start("2026-11-24T11:00:00"))
        from miaomory_codex import settings
        root = os.path.join(self.home, "memory")
        for f, k, v in (("USER.md", "What to call them", "老周"), ("IDENTITY.md", "Name", "团子")):
            p = os.path.join(root, f)
            t = open(p, encoding="utf-8").read().replace(f"- **{k}:** \n", f"- **{k}:** {v}\n")
            open(p, "w", encoding="utf-8").write(t)
        self.assertEqual(settings.engine().names(), ("老周", "团子"))
        self.assertNotIn("第一次见面", start("2026-11-26T11:00:00"))
        p = os.path.join(root, "USER.md")  # 名字只写在「姓名」一栏、「怎么称呼」空着，也算知道了
        t = open(p, encoding="utf-8").read().replace("- **What to call them:** 老周\n", "- **What to call them:** \n").replace("- **Name:** \n", "- **Name:** 周明\n")
        open(p, "w", encoding="utf-8").write(t)
        self.assertEqual(settings.engine().names(), ("周明", "团子"))
        self.assertNotIn("第一次见面", start("2026-11-28T11:00:00"))
        cfg = settings.load(write_default=True)

    def test_transcript_fallback(self):
        from miaomory_codex.transcript import user_message
        p = os.path.join(self.home, "t.jsonl")
        rows = [{"type": "response_item", "payload": {"type": "message", "role": "user", "content": [{"type": "input_text", "text": "<environment_context>x</environment_context>"}]}},
                {"type": "event_msg", "payload": {"type": "item_completed", "turn_id": "T1", "item": {"type": "UserMessage", "text": "新格式的用户消息"}}},
                {"type": "event_msg", "payload": {"type": "user_message", "message": "旧格式的用户消息"}},
                {"type": "response_item", "payload": {"type": "message", "role": "user", "content": [{"type": "input_text", "text": "第三种写法"}]}}]
        open(p, "w", encoding="utf-8").write("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n坏行\n")
        self.assertEqual(user_message(p, "T1"), "新格式的用户消息")
        self.assertEqual(user_message(p, None), "第三种写法")
        self.assertIsNone(user_message(os.path.join(self.home, "missing.jsonl"), "T1"))


class Mcp(EnvCase):
    def rpc(self, msgs, extra_env=None):
        env = dict(os.environ)
        env.update(extra_env or {})
        env["PYTHONPATH"] = os.pathsep.join([SRC, HOST])
        r = subprocess.run([sys.executable, "-m", "miaomory_codex", "mcp"], input="\n".join(json.dumps(m, ensure_ascii=False) for m in msgs) + "\n",
                           capture_output=True, text=True, env=env, timeout=60)
        return [json.loads(l) for l in r.stdout.strip().split("\n") if l.strip()]

    def test_protocol(self):
        out = self.rpc([{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26"}},
                        {"jsonrpc": "2.0", "method": "notifications/initialized"},
                        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
                        {"jsonrpc": "2.0", "id": 3, "method": "ping"},
                        {"jsonrpc": "2.0", "id": 4, "method": "nope"},
                        {"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "memory_search", "arguments": {"queries": ["花生"]}}},
                        {"jsonrpc": "2.0", "id": 6, "method": "tools/call", "params": {"name": "remember", "arguments": {"content": "用户对花生过敏"}}},
                        {"jsonrpc": "2.0", "id": 7, "method": "tools/call", "params": {"name": "remember", "arguments": {"content": "银行卡密码是 884422"}}},
                        {"jsonrpc": "2.0", "id": 8, "method": "tools/call", "params": {"name": "memory_get", "arguments": {"path": "../../etc/passwd"}}},
                        {"jsonrpc": "2.0", "id": 9, "method": "tools/call", "params": {"name": "memory_explain", "arguments": {"target": "x"}}},
                        {"jsonrpc": "2.0", "id": 10, "method": "tools/call", "params": {"name": "no_such_tool", "arguments": {}}}])
        by = {o["id"]: o for o in out}
        self.assertEqual(len(out), 10)  # 通知不回应
        self.assertEqual(by[1]["result"]["protocolVersion"], "2025-03-26")
        self.assertEqual(by[1]["result"]["serverInfo"]["name"], "miaomory")
        self.assertLessEqual(len(by[1]["result"]["instructions"]), 512)
        self.assertEqual(sorted(t["name"] for t in by[2]["result"]["tools"]), ["forget", "memory_explain", "memory_get", "memory_open_folder", "memory_search", "memory_settings", "remember"])
        self.assertEqual(by[3]["result"], {})
        self.assertEqual(by[4]["error"]["code"], -32601)
        self.assertIn("可以直接告诉用户记下了", by[6]["result"]["content"][0]["text"])
        self.assertIn("不能记", by[7]["result"]["content"][0]["text"])
        self.assertTrue(by[8]["result"]["content"][0]["text"].startswith("找不到"))
        self.assertTrue(by[10]["result"]["isError"])
        from miaomory_codex import settings
        self.assertEqual(len(settings.engine().db.pending_requests()), 1)

    def test_memory_settings_tool(self):
        """在对话里改记忆用的模型和推理强度：改完后台调用真的换了；不在可选范围里的拒绝、不改。"""
        os.makedirs(os.environ["CODEX_HOME"], exist_ok=True)
        json.dump({"models": [{"slug": "gpt-6-luna"}, {"slug": "gpt-6.2-sol"}, {"slug": "gpt-6.1-sol"},
                              {"slug": "gpt-hidden", "visibility": "hide"}]},
                  open(os.path.join(os.environ["CODEX_HOME"], "models_cache.json"), "w"))
        call = lambda args: {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "memory_settings", "arguments": args}}
        view = self.rpc([call({})])[0]["result"]["content"][0]["text"]
        self.assertIn("当前用 luna（自动用最新的 Luna，现在是 gpt-6-luna），推理强度 low", view)
        self.assertIn("gpt-6.2-sol", view)
        out = self.rpc([call({"model": "gpt-6.2-sol", "reasoning_effort": "medium"})])[0]["result"]
        self.assertFalse(out["isError"])
        self.assertIn("已改好：后台整理记忆现在用 gpt-6.2-sol（固定这个型号），推理强度 medium", out["content"][0]["text"])
        from miaomory_codex import settings
        cfg = settings.load()
        self.assertEqual((cfg["model"]["name"], cfg["model"]["reasoning_effort"]), ("gpt-6.2-sol", "medium"))
        self.assertNotIn("gpt-6.2-sol", cfg["model"]["fallback"])
        for bad in ({"reasoning_effort": "xhigh"}, {"model": "gpt-9-mega"}, {"model": "gpt-hidden"}):
            t = self.rpc([call(bad)])[0]["result"]["content"][0]["text"]
            self.assertIn("没有改动", t)
        self.assertEqual(settings.load()["model"]["name"], "gpt-6.2-sol")
        self.assertIn("已改好", self.rpc([call({"model": "gpt-6.1-sol"})])[0]["result"]["content"][0]["text"])  # 本机模型表里有的也能选
        from miaomory_codex.exec_model import CodexExecModel
        CodexExecModel(settings.load()).complete("你为一位助理写今晚的复盘", "x", task="nightly")
        a = self.logs()[-1]["argv"]
        self.assertEqual(a[a.index("-m") + 1], "gpt-6.1-sol")
        self.assertIn('model_reasoning_effort="medium"', a)

    def test_open_memory_folder(self):
        """在对话里说「打开记忆文件夹」：用访达打开记忆根目录（测试里换成一个只记录参数的命令）。"""
        rec = os.path.join(self.home, "opened.txt")
        opener = os.path.join(self.home, "open_test.py")
        with open(opener, "w", encoding="utf-8", newline="\n") as f:
            f.write(f"#!/usr/bin/env python3\nimport sys\nfrom pathlib import Path\nPath({rec!r}).write_text(sys.argv[1])\n")
        os.chmod(opener, 0o755)
        out = self.rpc([{"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "memory_open_folder", "arguments": {}}}],
                       {"MIAOMORY_OPEN_CMD": opener})[0]["result"]["content"][0]["text"]
        root = os.path.join(self.home, "memory")
        self.assertIn("已经在文件管理器中打开记忆文件夹", out)
        self.assertIn(root, out)
        import time
        for _ in range(50):
            if os.path.exists(rec):
                break
            time.sleep(0.1)
        self.assertEqual(open(rec).read().strip(), root)
        self.assertTrue(os.path.exists(os.path.join(root, "MEMORY.md")))  # 第一次打开前先把模板文件建好
        env = dict(os.environ, PYTHONPATH=os.pathsep.join([SRC, HOST]), MIAOMORY_OPEN_CMD=opener)
        os.remove(rec)
        r = subprocess.run([sys.executable, "-m", "miaomory_codex", "open"], capture_output=True, text=True, env=env, timeout=30)
        self.assertEqual(r.returncode, 0)
        self.assertIn(root, r.stdout)

    def test_internal_hides_tools(self):
        out = self.rpc([{"jsonrpc": "2.0", "id": 1, "method": "tools/list"}], {"MIAOMORY_INTERNAL": "1"})
        self.assertEqual(out[0]["result"]["tools"], [])


class Worker(EnvCase):
    def test_single_instance_and_spawn_guard(self):
        from miaomory_codex import spawn, worker
        fd = worker.acquire()
        self.assertIsNotNone(fd)
        self.assertTrue(spawn.worker_running())
        self.assertIsNone(worker.acquire())
        os.close(fd)
        self.assertFalse(spawn.worker_running())
        self.assertFalse(spawn.ensure_worker())  # MIAOMORY_NO_SPAWN=1

    def test_worker_picks_up_new_settings(self):
        """常驻的后台进程每一轮都重新读配置：改了模型不用重启就生效。"""
        from miaomory_codex import settings, worker
        from miaomory_codex.exec_model import CodexExecModel
        m = CodexExecModel(settings.load())
        self.assertEqual(m.name, "luna")
        settings.change_model("gpt-6.2-sol", "high")
        worker.refresh_model(m)
        self.assertEqual((m.name, m.cfg["model"]["reasoning_effort"]), ("gpt-6.2-sol", "high"))

    def test_doctor_runs(self):
        from miaomory_codex.cli import doctor
        r = doctor()
        self.assertTrue(r["python_ok"])
        self.assertEqual(r["codex_bin"], FAKE)
        self.assertEqual(r["disable_features_missing"], [])


if __name__ == "__main__":
    unittest.main()
