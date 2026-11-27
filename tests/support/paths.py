"""把 src/ 和 hosts/codex/ 加进 sys.path，并提供临时数据目录。"""
import os
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SRC = os.path.join(ROOT, "src")
HOST = os.path.join(ROOT, "hosts", "codex")
REF = os.path.join(ROOT, "tests", "reference")
for p in (SRC, HOST, os.path.join(ROOT, "tests")):
    if p not in sys.path:
        sys.path.insert(0, p)


def tmp_home():
    return tempfile.mkdtemp(prefix="miaomory-test-")
