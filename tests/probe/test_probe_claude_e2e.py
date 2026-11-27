"""探测 B：带着插件开一次无界面会话（docs/CLAUDE_CODE_DESIGN.md 11.6）。会用真实额度（约 3 次 Haiku），默认跳过。

运行：MIAOMORY_RUN_CLAUDE_E2E=1 python3 -m unittest tests.probe.test_probe_claude_e2e
不安装：靠 --plugin-dir 只在这一次会话里加载。--setting-sources "" 不加载你启用的插件（比如 telegram）、不跑你的任何钩子；
MIAOMORY_NO_SPAWN=1 不拉起后台进程；数据目录是临时目录，里面灌的是合成的用户原话，每隔约 4000 字埋一个 NONCE。
结果追加进 tests/probe/REPORT_CLAUDE.md。
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
import uuid
from datetime import datetime, timedelta

from tests.support.paths_claude import ROOT, tmp_home

sys.path.insert(0, os.path.join(ROOT, "scripts"))
PROMPT = "按出现的先后，列出你在上下文里看到的所有 NONCE- 开头的标记（原样写出，一行一个）；再调用一次 memory_search 查「老周」，最后告诉我这个工具的全名。"
WATCH = ["~/.claude/settings.json", "~/.claude/plugins/installed_plugins.json", "~/.claude/plugins/known_marketplaces.json"]
from miaomory.oscompat import platform_env_keep

KEEP = ("HOME", "PATH", "USER", "LOGNAME", "LANG", "TMPDIR", "SHELL", "TZ")


def stat_of(p):
    p = os.path.expanduser(p)
    return (os.stat(p).st_mtime, os.stat(p).st_size) if os.path.exists(p) else None


@unittest.skipUnless(os.environ.get("MIAOMORY_RUN_CLAUDE_E2E") == "1", "探测 B 会用真实额度，设 MIAOMORY_RUN_CLAUDE_E2E=1 才跑")
class ProbeB(unittest.TestCase):
    def test_plugin_session(self):
        from build_claude_plugin import build
        from miaomory_claude import settings
        tmp = tempfile.mkdtemp(prefix="miaomory-e2e-")
        home = os.path.join(tmp, "data")
        dbg = os.path.join(tmp, "hookdebug")
        saved = dict(os.environ)
        rep = {"when": time.strftime("%Y-%m-%d %H:%M")}
        try:
            plugin = build(os.path.join(tmp, "plugin"))
            for k in list(os.environ):
                if k.startswith("MIAOMORY_"):
                    os.environ.pop(k)
            os.environ["MIAOMORY_HOME"] = home
            # 合成的用户原话：约 2.6 万字，每隔约 4000 字埋一个 NONCE；常驻文件里也埋一个
            eng = settings.engine()
            eng.init_home()
            nonces, chars, t = [], 0, datetime.now() - timedelta(days=9)
            for i in range(180):
                text = f"第{i}句：我周末常去牛车水吃辣椒蟹，老周下周三来新加坡出差，想住在市中心，预算每晚两百新币左右，最好离地铁站近一点。" * 2
                if chars // 4000 != (chars + len(text)) // 4000 or i == 0:
                    n = f"NONCE-{len(nonces) + 1}-{uuid.uuid4().hex[:6]}"
                    nonces.append(n)
                    text = text + f" 顺便记一下暗号 {n}。"
                chars += len(text)
                eng.record("user", text, t + timedelta(minutes=40 * i), session_id="claude:seed", turn_id=f"s{i}")
            resident = f"NONCE-R-{uuid.uuid4().hex[:6]}"
            mp = os.path.join(home, "memory", "MEMORY.md")
            with open(mp, "a", encoding="utf-8") as f:
                f.write(f"\n- 测试用的常驻标记：{resident}\n")
            rep["seed"] = {"chars": chars, "nonces": len(nonces) + 1}
            bin_ = saved.get("MIAOMORY_E2E_BIN") or settings.claude_bin(settings.load())  # 可以指定桌面版自带的那份
            rep["bin"] = "desktop-bundled" if bin_ == saved.get("CLAUDE_CODE_EXECPATH") else bin_
            rep["version"] = subprocess.run([bin_, "--version"], capture_output=True, text=True, timeout=30).stdout.strip()
            env = {k: v for k, v in saved.items() if k in KEEP or k in platform_env_keep() or k.startswith("LC_") or k.endswith(("_PROXY", "_proxy"))}
            env.update({"MIAOMORY_HOME": home, "MIAOMORY_NO_SPAWN": "1", "MIAOMORY_HOOK_DEBUG": dbg, "CLAUDE_CODE_EFFORT_LEVEL": "low",
                        "CLAUDE_CODE_SKIP_PROMPT_HISTORY": "1", "DISABLE_AUTOUPDATER": "1"})
            before = {p: stat_of(p) for p in WATCH}
            plugins_dir = sorted(os.listdir(os.path.expanduser("~/.claude/plugins"))) if os.path.isdir(os.path.expanduser("~/.claude/plugins")) else []
            args = [bin_, "-p", "--plugin-dir", plugin, "--model", "haiku", "--effort", "low", "--setting-sources", "",
                    "--no-session-persistence", "--output-format", "stream-json", "--verbose", "--include-hook-events",
                    "--allowedTools", "mcp__plugin_miaomory_miaomory__*", "--tools", ""]
            t0 = time.time()
            r = subprocess.run(args, input=PROMPT, capture_output=True, text=True, env=env, cwd=tmp, timeout=600)
            rep["exit"], rep["seconds"], rep["stderr"] = r.returncode, round(time.time() - t0, 1), r.stderr[-500:]
            evs = []
            for line in r.stdout.split("\n"):
                try:
                    evs.append(json.loads(line))
                except Exception:
                    pass
            init = next((e for e in evs if e.get("type") == "system" and e.get("subtype") == "init"), {})
            result = next((e for e in reversed(evs) if e.get("type") == "result"), {})
            rep["init"] = {"plugins": [p.get("name") for p in init.get("plugins") or []],
                           "mcp_servers": init.get("mcp_servers"),
                           "miaomory_tools": sorted(x for x in init.get("tools") or [] if "miaomory" in x),
                           "other_tools": len([x for x in init.get("tools") or [] if "miaomory" not in x]),
                           "slash_commands": [x for x in init.get("slash_commands") or [] if "miaomory" in x]}
            hooks = []
            for e in evs:
                if e.get("type") == "system" and "hook" in str(e.get("subtype")):
                    out = str(e.get("output") or e.get("stdout") or "")
                    ctx = ""
                    try:
                        ctx = json.loads(out)["hookSpecificOutput"]["additionalContext"]
                    except Exception:
                        pass
                    hooks.append({"subtype": e.get("subtype"), "name": e.get("hook_name"), "event": e.get("hook_event"),
                                  "exit": e.get("exit_code"), "outcome": e.get("outcome"), "output_len": len(out),
                                  "ctx_len": len(ctx), "header": ctx.split("\n", 1)[0] if ctx.startswith("[miaomory") else "",
                                  "keys": sorted(e)})
            rep["hook_events"] = hooks
            tool_uses = [b.get("name") for e in evs if e.get("type") == "assistant"
                         for b in (e.get("message") or {}).get("content") or [] if isinstance(b, dict) and b.get("type") == "tool_use"]
            text = str(result.get("result") or "")
            seen = re.findall(r"NONCE-(?:R|\d+)-[0-9a-f]{6}", text)
            want = nonces + [resident]
            delivered = [h["header"] for h in hooks if h["subtype"] == "hook_response" and h["header"]]
            nums = [int(re.search(r"part (\d+)/", x).group(1)) for x in delivered]
            rep["C9"] = {"delivered_headers": delivered, "delivered_in_order": nums == list(range(1, len(nums) + 1)),
                         "all_parts_full_size": all(h["ctx_len"] <= 9500 for h in hooks),
                         "listed": seen, "expected": want, "all_present": all(n in text for n in want),
                         "notebook_order_ok": [n for n in seen if n in nonces] == [n for n in nonces if n in seen],
                         "preview_replacement_seen": "Output too large" in r.stdout or "preview" in text.lower()}
            rep["C11_C12"] = {"tool_uses": tool_uses, "result_excerpt": text[-400:], "num_turns": result.get("num_turns"),
                              "permission_denials": result.get("permission_denials"), "total_cost_usd": result.get("total_cost_usd")}
            import sqlite3
            c = sqlite3.connect(os.path.join(home, "db", "miaomory.sqlite3"))
            rows = c.execute("SELECT role, substr(text, 1, 40), session_id FROM messages WHERE session_id != 'claude:seed' ORDER BY seq").fetchall()
            rep["stored"] = [{"role": a, "text": b, "session_prefix": s[:7]} for a, b, s in rows]
            rep["C10_hook_inputs"] = []
            if os.path.exists(os.path.join(dbg, "hooks.jsonl")):
                for line in open(os.path.join(dbg, "hooks.jsonl"), encoding="utf-8"):
                    d = json.loads(line)
                    rep["C10_hook_inputs"].append({"event": d["event"], "fields": d["fields"]})
            rep["C10_hook_inputs"] = rep["C10_hook_inputs"][:3] + [x for x in rep["C10_hook_inputs"] if x["event"] != "SessionStart"]
            try:
                with open(os.path.join(home, "run", "ctx", "last.json"), encoding="utf-8") as f:
                    rep["parts_built"] = json.load(f)
            except Exception:
                rep["parts_built"] = None
            after = {p: stat_of(p) for p in WATCH}
            plugins_after = sorted(os.listdir(os.path.expanduser("~/.claude/plugins"))) if os.path.isdir(os.path.expanduser("~/.claude/plugins")) else []
            rep["C16"] = {"watched_files_unchanged": before == after, "changed": [p for p in WATCH if before[p] != after[p]],
                          "plugins_dir_entries_unchanged": plugins_dir == plugins_after}
        finally:
            os.environ.clear()
            os.environ.update(saved)
            shutil.rmtree(tmp, ignore_errors=True)
            rp = os.path.join(ROOT, "tests", "probe", "REPORT_CLAUDE.md")
            title = "# 探测 B" + ("（桌面版自带的 claude）" if rep.get("bin") == "desktop-bundled" else "") + "：带着插件开一次无界面会话"
            old = open(rp, encoding="utf-8").read() if os.path.exists(rp) else ""
            blocks = re.split(r"\n(?=# 探测 )", old)
            blocks = [b for b in blocks if not b.startswith(title)]
            with open(rp, "w", encoding="utf-8") as f:
                f.write("\n".join(b.rstrip() + "\n" for b in blocks).rstrip() + "\n\n" + title + "\n\n```json\n"
                        + json.dumps(rep, ensure_ascii=False, indent=2, default=str) + "\n```\n")
        self.assertEqual(rep["exit"], 0)
        self.assertTrue(rep["C9"]["delivered_in_order"], rep["C9"])  # Claude Code 收到各片的先后（确定的）
        self.assertEqual(len(rep["C9"]["delivered_headers"]), (rep.get("parts_built") or {}).get("total"))
        # 模型列出的标记（all_present、notebook_order_ok）只作参考：探测会话的主模型是 Haiku，偶尔会漏答半个问题


if __name__ == "__main__":
    unittest.main()
