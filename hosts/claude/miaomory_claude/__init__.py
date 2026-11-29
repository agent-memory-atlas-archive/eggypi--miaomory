"""Miaomory 的 Claude Code 适配层：三个钩子（开会话分片注入）、一个本机 MCP 服务、一个后台进程，以及用 `claude -p` 实现的后台模型。

规矩：只调引擎的公开接口；不 import miaomory_codex；不改引擎和 Codex 版（docs/CLAUDE_CODE_DESIGN.md 4.1）。
"""
PLUGIN_VERSION = "0.1.5"
