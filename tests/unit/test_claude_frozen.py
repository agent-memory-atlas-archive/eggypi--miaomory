"""冻结检查（docs/CLAUDE_CODE_DESIGN.md 11.2）：引擎和 Codex 版一行没动；同源文件没走样；照搬的提示语逐字相同。"""
import hashlib
import json
import os
import re
import unittest

from tests.support.paths_claude import ROOT

MANIFEST = os.path.join(ROOT, "tests", "support", "claude_frozen_manifest.json")


def current():
    out = {}
    for base in ("src/miaomory", "hosts/codex"):
        for dp, dns, fs in os.walk(os.path.join(ROOT, base)):
            dns[:] = [d for d in dns if d != "__pycache__"]
            for f in sorted(fs):
                if f.endswith(".pyc") or f == ".DS_Store":
                    continue
                p = os.path.join(dp, f)
                with open(p, "rb") as fh:
                    out[os.path.relpath(p, ROOT).replace(os.sep, "/")] = hashlib.sha256(fh.read()).hexdigest()
    return out


class Frozen(unittest.TestCase):
    def test_engine_and_codex_unchanged(self):
        with open(MANIFEST, encoding="utf-8") as f:
            want = json.load(f)
        got = current()
        self.assertEqual(sorted(got), sorted(want), "src/miaomory 或 hosts/codex 下多了或少了文件")
        changed = [p for p in want if got.get(p) != want[p]]
        self.assertEqual(changed, [], "这些文件被改动了")

    def test_same_origin(self):
        for f in ("logs.py", "opener.py"):
            with open(os.path.join(ROOT, "hosts", "codex", "miaomory_codex", f), encoding="utf-8") as fh:
                codex = fh.read()
            with open(os.path.join(ROOT, "hosts", "claude", "miaomory_claude", f), encoding="utf-8") as fh:
                claude = fh.read()
            self.assertEqual(claude.replace("miaomory_claude", "miaomory_codex"), codex, f)

    def test_host_note_copied_lines(self):
        import miaomory_claude.hooks as ch
        src = open(os.path.join(ROOT, "hosts", "codex", "miaomory_codex", "hooks.py"), encoding="utf-8").read()
        codex_note = re.search(r'HOST_NOTE = """(.*?)"""', src, re.S).group(1)
        codex_onboard = re.search(r'ONBOARD_NOTE = """(.*?)"""', src, re.S).group(1)

        def norm(lines):
            return [re.sub(r"（mcp__[a-z_]+__[a-z_]+）", "", l) for l in lines]
        cl = ch.HOST_NOTE.split("\n")
        cx = codex_note.split("\n")
        self.assertEqual(norm(cl[2:10]), norm(cx[2:10]))  # 照搬的八条
        self.assertEqual(cl[0], cx[0])
        self.assertEqual(len(cl), len(cx) + 2)  # 另加两条：memory_status、和自带 auto memory 的分工
        self.assertEqual(norm(ch.ONBOARD_NOTE.split("\n")), norm(codex_onboard.split("\n")))
        self.assertNotIn("mcp__miaomory__", ch.HOST_NOTE + ch.ONBOARD_NOTE)


if __name__ == "__main__":
    unittest.main()
