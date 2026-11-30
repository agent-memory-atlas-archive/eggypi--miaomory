# Miaomory · 从这里开始

共用记忆引擎 + Codex 0.1.10、Claude Code 0.1.6 两个插件（Mac 和 Windows）。WorkBuddy 版已停做，成果在 `archive/workbuddy-2026-11-24/`，不参与测试和发布。

- 安装：[README.md](README.md) 的「安装」一节；给 Agent 看的是 [INSTALL_FOR_AGENTS.md](INSTALL_FOR_AGENTS.md)。
- Windows 适配：[docs/WINDOWS_RELEASE.md](docs/WINDOWS_RELEASE.md)（其中 WorkBuddy 的部分已停做）。
- 跑测试（两个 Python 都要过）：`python3 -m unittest discover -s tests -t . -p 'test_*.py'`。
- 做发布附件：`python3 scripts/make_release.py`。
