"""Miaomory 钩子：每一轮结束，把 Claude 的回复记下来。只读写本机的记忆数据，不调模型、不联网；任何情况下都以退出码 0 退出。"""
import os
import runpy
import sys

sys.argv = [sys.argv[0], "stop"]
runpy.run_path(os.path.join(os.path.dirname(os.path.abspath(__file__)), "hook.py"), run_name="__main__")
