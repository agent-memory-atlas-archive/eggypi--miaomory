"""miaomory 的 Codex 适配层：三个钩子、一个本机 MCP 服务、一个后台进程，以及用 codex exec 实现的后台模型。

规矩（docs/DESIGN.md 4.1）：只调引擎的公开接口；不直接碰记忆文件和数据库。
"""
