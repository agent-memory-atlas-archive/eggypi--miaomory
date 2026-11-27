"""「没改设计」的第一层证据：参考副本完好；搬来的评测代码只改了导入；配置和提示词逐字一致。"""
import difflib
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import shutil
import unittest

from tests.support.paths import REF, ROOT, SRC

# 附录 A 的指纹
EXPECTED = {
    "newmem.py": "40e6d47c3e4b5cd01570227f288f951712d6e6af542ca3aabecbc3c75840569d",  # 原件是 bd771533ad67…：公开前把文档字符串里的项目名换成「原型项目」，代码一字未动
    "newmem_opt.py": "b1d4b5a4a401dc440ab2d87e3820a07cedc364a31363e974482ee93ff5ce332a",
    "llm.py": "71f03a511f837c03d383c20791b1bb5c8c20b2048683d6b944bebee5867bd5aa",
    "tests_opt.py": "3e6ca4dd4453511b88c4d809855e01b619bbab885fed79d4bd1c8c85e6ba40cf",
    "r12a.json": "578365cf7d9bcdae8911553af85957a3e83ee04095cefa769a2a0580a3862a83",
}
ALLOWED = {
    "newmem.py": [("import llm", "from . import llm")],
    "newmem_opt.py": [("import llm", "from . import llm"), ("import newmem", "from . import newmem"),
                      ("from newmem import (", "from .newmem import (")],
}


def sha(p):
    return hashlib.sha256(open(p, "rb").read()).hexdigest()


class ReferenceCopies(unittest.TestCase):
    def test_fingerprints(self):
        for f, h in EXPECTED.items():
            self.assertEqual(sha(os.path.join(REF, f)), h, f)

    def test_original_unit_tests_pass(self):
        d = tempfile.mkdtemp()
        try:
            for f in ("newmem.py", "newmem_opt.py", "llm.py", "tests_opt.py"):
                shutil.copy(os.path.join(REF, f), d)
            r = subprocess.run([sys.executable, "tests_opt.py"], cwd=d, capture_output=True, text=True, timeout=120)
            self.assertIn("全部通过", r.stdout[-200:], r.stdout[-500:] + r.stderr[-500:])
        finally:
            shutil.rmtree(d)


class Vendored(unittest.TestCase):
    def test_original_unit_tests_on_vendored_code(self):
        """评测里原有的单元检查，直接对着搬进插件的那份代码跑：newmem、newmem_opt、llm 三个名字都指向 miaomory.core。"""
        d = tempfile.mkdtemp()
        try:
            shutil.copy(os.path.join(REF, "tests_opt.py"), d)
            for name in ("newmem", "newmem_opt", "llm"):
                open(os.path.join(d, f"{name}.py"), "w").write(
                    f"import sys\nfrom miaomory.core import {name} as _m\nsys.modules[__name__] = _m\n")
            env = dict(os.environ, PYTHONPATH=SRC)
            r = subprocess.run([sys.executable, "tests_opt.py"], cwd=d, capture_output=True, text=True, timeout=120, env=env)
            self.assertIn("全部通过", r.stdout[-200:], r.stdout[-800:] + r.stderr[-800:])
            self.assertGreaterEqual(r.stdout.count("✓"), 130)
        finally:
            shutil.rmtree(d)

    def test_only_imports_changed(self):
        for f, pairs in ALLOWED.items():
            a = open(os.path.join(REF, f), encoding="utf-8").read().split("\n")
            b = open(os.path.join(SRC, "miaomory", "core", f), encoding="utf-8").read().split("\n")
            self.assertEqual(len(a), len(b), f)
            diffs = [(x, y) for x, y in zip(a, b) if x != y]
            for x, y in diffs:
                self.assertTrue(any(x.startswith(p) and y == p2 + x[len(p):] for p, p2 in pairs), f"{f}: {x!r} -> {y!r}")
            self.assertEqual(len(diffs), len(pairs), f)

    def test_r12a_config(self):
        from miaomory.config import R12A
        self.assertEqual(R12A, json.load(open(os.path.join(REF, "r12a.json"), encoding="utf-8")))

    def test_prompts_identical(self):
        """主要提示词在参考侧和搬来的代码里逐字一致（任何人改了一个标点就红）。"""
        sys.path.insert(0, REF)
        try:
            import newmem as rn
            import newmem_opt as ro
        finally:
            sys.path.remove(REF)
        from miaomory.core import newmem as vn, newmem_opt as vo
        from miaomory.config import R12A
        from miaomory import engine
        for name in ("BOOK", "BOOK_R2", "RECON_ONE", "REL2", "NIGHT2", "SYN"):
            self.assertEqual(getattr(ro.OptMemory, name), getattr(vo.OptMemory, name), name)
        self.assertEqual(rn.NewMemory.TIDY, vn.NewMemory.TIDY)
        self.assertEqual(rn.MAIN_PROMPT, vn.MAIN_PROMPT)
        self.assertEqual(rn.LANG_LINE, vn.LANG_LINE)
        self.assertEqual(rn.LANG_RULE, vn.LANG_RULE)
        self.assertEqual(ro.NB_LABEL, engine.NB_LABEL)
        self.assertEqual(rn.NEW_TOOLS[0], vn.NEW_TOOLS[0])
        self.assertEqual(ro.OPT_TOOLS[1], vo.OPT_TOOLS[1])
        m1, m2 = ro.OptMemory.__new__(ro.OptMemory), vo.OptMemory.__new__(vo.OptMemory)
        m1.cfg, m2.cfg = {**ro.DEFAULT, **R12A}, {**vo.DEFAULT, **R12A}
        self.assertEqual(m1.book_system(), m2.book_system())
        self.assertTrue(engine.THREE_SECTIONS.startswith("# 常驻上下文") and rn.MAIN_PROMPT.endswith(engine.THREE_SECTIONS))
        src = open(os.path.join(REF, "newmem_opt.py"), encoding="utf-8").read()
        self.assertIn(engine.NB_TITLE, src)
        self.assertIn(engine.LANG_HINT.strip(), src)

    def test_forget_prompt_from_v1(self):
        from miaomory import engine
        self.assertTrue(engine.FORGET_SYSTEM.startswith("用户要求助理忘掉一件事。从下面的清单里找出确实属于这件事的内容。"))

    def test_no_network_imports(self):
        bad = ("import socket", "import urllib", "from urllib", "import http.client", "from http", "import requests", "import ssl")
        for base in (os.path.join(SRC, "miaomory"), os.path.join(ROOT, "hosts", "codex", "miaomory_codex")):
            for dp, _, fs in os.walk(base):
                for f in fs:
                    if f.endswith(".py"):
                        txt = open(os.path.join(dp, f), encoding="utf-8").read()
                        for b in bad:
                            self.assertNotIn(b, txt, f"{f}: {b}")


if __name__ == "__main__":
    unittest.main()
