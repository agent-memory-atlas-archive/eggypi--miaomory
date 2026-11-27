"""探测 A：真调 `claude -p`（docs/CLAUDE_CODE_DESIGN.md 11.5）。会用真实额度，默认跳过。

运行：MIAOMORY_RUN_CLAUDE_PROBE=1 python3 -m unittest tests.probe.test_probe_claude
- 第 0 步（不花额度）：claude auth status。没登录就停下。
- 第 1 步（不花额度）：用一个不存在的模型名跑一次，看失败时的样子和退出码（C3）。
- 第 2 步（一次 Haiku）：7.1 的全套参数，只把输出换成 stream-json --verbose，看 system/init 里加载了什么（C2、C4、C6、C7）。
- 第 3 步（一次 Haiku）：走插件自己的 ClaudePrintModel.complete，验证真实代码路径。
- 第 4 步（不花额度，有桌面版时）：桌面版自带的那份 claude 能不能用同一份登录（只跑 auth status）。
内容和用户数据无关：系统提示词里藏一个随机口令，要求模型原样交回。数据目录是临时目录。结果写进 tests/probe/REPORT_CLAUDE.md。
"""
import json
import os
import shutil
import subprocess
import time
import unittest
import uuid

from tests.support.paths_claude import ROOT, tmp_home

PROJECTS = os.path.expanduser("~/.claude/projects")


def count_project_files():
    return sum(len(fs) for _, _, fs in os.walk(PROJECTS)) if os.path.isdir(PROJECTS) else 0


def top_keys(p):
    try:
        with open(os.path.expanduser(p), encoding="utf-8") as f:
            d = json.load(f)
        return {k: json.dumps(v, sort_keys=True, default=str)[:2000] for k, v in d.items()} if isinstance(d, dict) else {}
    except Exception:
        return {}


def size(p):
    p = os.path.expanduser(p)
    return os.path.getsize(p) if os.path.exists(p) else None


@unittest.skipUnless(os.environ.get("MIAOMORY_RUN_CLAUDE_PROBE") == "1", "探测 A 会用真实额度，设 MIAOMORY_RUN_CLAUDE_PROBE=1 才跑")
class ProbeA(unittest.TestCase):
    def test_real_claude(self):
        from miaomory_claude import settings
        from miaomory_claude.print_model import ClaudePrintModel, child_env
        home = tmp_home()
        saved = dict(os.environ)
        for k in list(os.environ):
            if k.startswith("MIAOMORY_"):
                os.environ.pop(k)
        os.environ["MIAOMORY_HOME"] = home
        rep = {"when": time.strftime("%Y-%m-%d %H:%M")}
        try:
            cfg = settings.load()
            bin_ = settings.claude_bin(cfg)
            m = ClaudePrintModel(cfg, home)
            caps = m.caps(bin_)
            rep["claude"] = {"bin": bin_, "version": caps.get("version"), "missing_required": m.missing_required(caps),
                             "has_safe_mode": "--safe-mode" in caps["flags"], "has_setting_sources": "--setting-sources" in caps["flags"]}
            env = child_env(cfg, "low")
            cwd = m._cwd()
            # 第 0 步
            r = subprocess.run([bin_, "auth", "status"], capture_output=True, text=True, env=env, cwd=cwd, timeout=30, stdin=subprocess.DEVNULL)
            st = {}
            try:
                st = json.loads(r.stdout)
            except Exception:
                pass
            rep["C1_auth"] = {"exit": r.returncode, "loggedIn": st.get("loggedIn"), "authMethod": st.get("authMethod"),
                              "loginExpiresAt": st.get("loginExpiresAt")}
            if r.returncode != 0:
                self.skipTest("命令行版 claude 没有登录：需要你在终端里运行 claude auth login")
            before = {"projects": count_project_files(), "claude_json": top_keys("~/.claude.json"),
                      "history": size("~/.claude/history.jsonl"), "settings": size("~/.claude/settings.json")}
            nonce = uuid.uuid4().hex[:12]
            system = f"PROBE：这是一次连通性探路调用。口令是 {nonce}。只输出 JSON。"
            user = "只输出 JSON：把系统提示词里的口令原样填进 nonce 字段，ok 填 true。"
            # 第 1 步
            args = m.build_args(bin_, "claude-nonexistent-model-0", system, "probe", caps)
            t0 = time.time()
            r = subprocess.run(args, input=user, capture_output=True, text=True, env=env, cwd=cwd, timeout=120)
            res = ClaudePrintModel.result_of(r.stdout) or {}
            rep["C3_bad_model"] = {"exit": r.returncode, "seconds": round(time.time() - t0, 1), "is_error": res.get("is_error"),
                                   "result": str(res.get("result") or "")[:300], "stderr": r.stderr[-300:], "keys": sorted(res),
                                   "classified_as": ClaudePrintModel.classify((res.get("result") or "") + r.stderr)}
            # 第 2 步
            args = m.build_args(bin_, "haiku", system, "probe", caps, output_format="stream-json")
            t0 = time.time()
            r = subprocess.run(args, input=user, capture_output=True, text=True, env=env, cwd=cwd, timeout=240)
            init, result = {}, {}
            for line in r.stdout.split("\n"):
                try:
                    ev = json.loads(line)
                except Exception:
                    continue
                if ev.get("type") == "system" and ev.get("subtype") == "init":
                    init = ev
                if ev.get("type") == "result":
                    result = ev
            rep["C2_C4_stream"] = {"exit": r.returncode, "seconds": round(time.time() - t0, 1), "stderr": r.stderr[-300:],
                                   "init_keys": sorted(init), "model": init.get("model"), "tools": init.get("tools"),
                                   "mcp_servers": init.get("mcp_servers"), "plugins": init.get("plugins"),
                                   "slash_commands": (init.get("slash_commands") or [])[:10], "skills": init.get("skills"),
                                   "agents": init.get("agents"), "permissionMode": init.get("permissionMode"),
                                   "nonce_returned": nonce in str(result.get("result") or ""), "result_keys": sorted(result),
                                   "num_turns": result.get("num_turns"), "usage": result.get("usage"),
                                   "total_cost_usd": result.get("total_cost_usd"), "modelUsage": result.get("modelUsage"),
                                   "permission_denials": result.get("permission_denials")}
            # 第 3 步
            t0 = time.time()
            out = m.complete(system, user, task="probe")
            rep["real_code_path"] = {"seconds": round(time.time() - t0, 1), "nonce_returned": nonce in out, "answer": out[:200],
                                     "usage": m.last_usage, "tool_violations": m.tool_violations}
            after = {"projects": count_project_files(), "claude_json": top_keys("~/.claude.json"),
                     "history": size("~/.claude/history.jsonl"), "settings": size("~/.claude/settings.json")}
            ck = set(before["claude_json"]) | set(after["claude_json"])
            rep["C5_traces"] = {"project_files_added": after["projects"] - before["projects"],
                                "claude_json_keys_changed": sorted(k for k in ck if before["claude_json"].get(k) != after["claude_json"].get(k)),
                                "history_unchanged": before["history"] == after["history"], "settings_unchanged": before["settings"] == after["settings"]}
            # 第 4 步：桌面版自带的 claude
            dbin = saved.get("CLAUDE_CODE_EXECPATH")
            if dbin and os.path.exists(dbin):
                r = subprocess.run([dbin, "auth", "status"], capture_output=True, text=True, env=env, cwd=cwd, timeout=30, stdin=subprocess.DEVNULL)
                try:
                    st = json.loads(r.stdout)
                except Exception:
                    st = {}
                rep["desktop_bundled_claude"] = {"exit": r.returncode, "loggedIn": st.get("loggedIn"), "authMethod": st.get("authMethod")}
        finally:
            os.environ.clear()
            os.environ.update(saved)
            shutil.rmtree(home, ignore_errors=True)
            with open(os.path.join(ROOT, "tests", "probe", "REPORT_CLAUDE.md"), "w", encoding="utf-8") as f:
                f.write("# 探测 A：真调 claude -p\n\n```json\n" + json.dumps(rep, ensure_ascii=False, indent=2, default=str) + "\n```\n")
        self.assertTrue(rep["real_code_path"]["nonce_returned"])


if __name__ == "__main__":
    unittest.main()
