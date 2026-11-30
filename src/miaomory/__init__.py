"""Miaomory：给常驻 Agent 用的长期记忆引擎（喜欢猫的人起的名字）。

引擎只用 Python 标准库，不认识任何宿主。宿主（Codex 插件、Personal Agent……）通过
MemoryEngine 的公开接口收消息、读记忆，并提供一个 BackgroundModel 给后台整理用。
改名时改 NAME，以及两个包的目录名和插件清单里的名字（见 docs/DESIGN.md 4.2）。
"""
NAME = "miaomory"
VERSION = "0.1.10"
