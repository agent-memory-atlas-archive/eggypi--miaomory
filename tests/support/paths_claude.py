"""把 src/ 和 hosts/claude/ 加进 sys.path（不加 hosts/codex/，两个适配层互不依赖）。"""
import os
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SRC = os.path.join(ROOT, "src")
HOST = os.path.join(ROOT, "hosts", "claude")
for p in (SRC, HOST, os.path.join(ROOT, "tests")):
    if p not in sys.path:
        sys.path.insert(0, p)


def tmp_home():
    return tempfile.mkdtemp(prefix="miaomory-claude-test-")
