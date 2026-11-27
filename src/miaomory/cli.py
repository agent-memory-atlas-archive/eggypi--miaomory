"""python3 -m miaomory <子命令>：只读写本机数据，不调模型，不联网（docs/DESIGN.md 6.8）。

数据目录取环境变量 MIAOMORY_HOME，默认 ~/.miaomory。
"""
import argparse
import json
import os
import sys

from . import NAME
from .engine import MemoryEngine


def _engine():
    home = os.path.abspath(os.path.expanduser(os.environ.get(f"{NAME.upper()}_HOME") or f"~/.{NAME}"))
    e = MemoryEngine(home)
    e.init_home()
    return e


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog=NAME)
    sub = ap.add_subparsers(dest="cmd")
    sub.add_parser("init")
    s = sub.add_parser("status")
    s.add_argument("--json", action="store_true")
    for n in ("standing", "notebook", "context"):
        sub.add_parser(n)
    r = sub.add_parser("recall")
    r.add_argument("text")
    q = sub.add_parser("search")
    q.add_argument("queries", nargs="+")
    g = sub.add_parser("get")
    g.add_argument("path")
    g.add_argument("--from-line", type=int, default=1)
    g.add_argument("--lines", type=int, default=80)
    x = sub.add_parser("explain")
    x.add_argument("target")
    a = ap.parse_args(argv)
    if not a.cmd:
        ap.print_help()
        return 0
    e = _engine()
    now = e.local_now()
    if a.cmd == "init":
        print(e.home)
    elif a.cmd == "status":
        st = e.status()
        print(json.dumps(st, ensure_ascii=False, indent=None if a.json else 2, default=str))
    elif a.cmd == "standing":
        print(e.standing(now))
    elif a.cmd == "notebook":
        print(e.notebook_block(now))
    elif a.cmd == "context":
        print(e.session_context(now))
    elif a.cmd == "recall":
        print(f"<运行时上下文>\n{e.runtime_context(a.text, now)}\n</运行时上下文>")
    elif a.cmd == "search":
        print(e.search(a.queries, now))
    elif a.cmd == "get":
        print(e.get_file(a.path, a.from_line, a.lines, now=now))
    elif a.cmd == "explain":
        print(e.explain(a.target, now))
    return 0
