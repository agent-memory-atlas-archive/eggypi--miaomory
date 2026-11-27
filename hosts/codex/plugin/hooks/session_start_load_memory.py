"""Miaomory 钩子：开会话时，把你的长期记忆（常驻文件和你说过的原话）带给 Codex。只读写本机的记忆数据，不调模型、不联网；任何情况下都以退出码 0 退出。"""
import os
import runpy
import sys

sys.argv = [sys.argv[0], "session-start"]
runpy.run_path(os.path.join(os.path.dirname(os.path.abspath(__file__)), "hook.py"), run_name="__main__")
