# Miaomory Windows 适配与发布说明 · 2026-11-24

Windows 同事交付时是 **Codex 0.1.7、Claude Code 0.1.3**（另有 WorkBuddy 0.1.3，2026-11-24 起停做，原文和成果在 `archive/workbuddy-2026-11-24/`）。合并回 Mac 后发布为 Codex 0.1.8、Claude Code 0.1.4。两个客户端各自安装后，同一 Windows 用户可以跨端查询记忆。默认记忆库为 `%USERPROFILE%\.miaomory`。自定义 `MIAOMORY_HOME` 时，两个客户端应指向同一目录。

| 文件 | 用途 |
| --- | --- |
| `miaomory-src.zip`（`python3 scripts/make_release.py` 生成） | 发布用的完整源码。Windows 用户解压后运行 `install.ps1`，在本机现打包再安装。 |

## 本次改动

| 位置 | 改动及用途 |
| --- | --- |
| `src/miaomory/oscompat.py` 和两个宿主的 `spawn.py`、`worker.py` | Windows 用字节区间锁让两个后台进程互斥，用原生进程查询判断存活。钩子以分离方式启动后台任务，模型调用超时会清理子进程树。在 macOS 上继续使用系统文件锁和进程组。 |
| 两个宿主的模型适配器和设置模块 | 在 Windows 定位原生 Codex、Claude 及 npm 包内的可执行文件。模型参数直接传给可执行文件，保留中文、多行文本和引号。子进程继承 Windows 运行和定位用户配置所需的环境变量。Claude 后台支持可选的本地配置 claude.https_proxy，已设置的 HTTPS_PROXY 环境变量优先。 |
| 钩子、MCP、文件管理器及 Claude 分片 | 标准输入输出使用 UTF-8。Windows 钩子有超时保护，文件夹用资源管理器打开。并发写入模板、缓存、配置、分片时使用独立临时文件，在目标被暂时占用时重试替换。 |
| 共用记忆读取 | Windows 路径检查考虑大小写、盘符及保留目录，继续保护遗忘留档。数据库沿用已有结构。 |
| 构建脚本及 `install.ps1` | 按构建平台生成宿主启动配置。Windows 的 MCP 使用本机 Python 的完整路径，Codex 钩子通过运行时提供的插件目录找到脚本。安装脚本先构建再调用宿主的插件命令，市场保存在 `%LOCALAPPDATA%\Miaomory\marketplace`。 |
| 测试 | 适配 Windows 的临时路径、权限、进程锁、管道以及假模型脚本。Codex 真实连通性测试使用单独的输出结构，允许模型返回测试要求的随机口令。更新适配后的文件指纹。 |

## Windows 安装与复查

### Codex 和 Claude Code

在完整源码包的 `miaomory` 目录打开 PowerShell。安装 Codex 和 Claude Code 两端时运行下面的命令，也可以按需把 `both` 换成 `codex` 或 `claude`。需要本机已有相应客户端和 Python 3.9 或更新版本。

```powershell
.\install.ps1 -Target both
```

支持 `-DryRun` 预览、`-From <本地源码目录>` 和 `-Uninstall`。卸载命令移除所选客户端的插件，记忆仍保存在用户数据目录。Windows 要使用 IANA 时区名时，可给运行插件的 Python 安装时区数据库。

```powershell
py -3 -m pip install --user tzdata
```

- Codex 安装后，在 `/hooks` 审阅并信任 Miaomory 的三个事件，然后开新对话。它们分别负责开场加载、保存用户消息和保存回复。
- Claude Code 在新会话或执行 `/reload-plugins` 后加载。可通过 `/miaomory:status` 查看状态。
- Claude Code 使用自定义模型服务时，Miaomory 默认暂停 Claude 侧的后台整理。若要把共用记忆里的待整理对话发送给该服务，在用户自己的 Miaomory 配置中设置 `claude.load_user_settings` 为 `true`。

## Windows 实测

使用原生 Windows、Python 3.12.8、Codex 桌面运行时 0.171.0-alpha.13.2 和 Claude Code 2.1.325。

- Codex 和 Claude Code 的安装命令均成功。Codex 桌面运行时枚举出 7 个 MCP 工具和三个钩子。Claude Code 的运行时报告 MCP 已连接，共 8 个工具，开场事件的 12 个分片钩子均在隔离数据目录留下了执行记录。
- Claude Code 在隔离用户目录中完成了一轮本地模拟模型对话。实际客户端触发 SessionStart、UserPromptSubmit 和 Stop 三种事件，两条中文消息逐字写入 SQLite。另用已安装的用户级插件和本机已配置的模型服务验证了一轮虚构对话，三种钩子均成功，双方原文与数据库一致。通过本机代理，Claude 后台也将虚构对话整理进了每日记忆文件。
- 使用安装后的入口，向 Codex 和 Claude Code 分别输入一轮含中文和 emoji 的测试对话，另一端的 `memory_get` 均读回原文。测试目录名包含空格、中文和 emoji。
- 原有测试 125 项中，122 项通过，3 项真实模型探测按开关跳过。另行运行的 Codex 真实模型探测正确返回了随机口令。已安装的 Codex 后台工作进程还通过真实模型整理了一轮虚构中文对话，并将内容写入独立测试目录的每日记忆文件。后台独立进程在启动它的父进程退出后，用假模型完成了记账。
- 这次在 Windows 实测。macOS 的回归测试、构建和发布由维护者在 Mac 上执行。

## 带回 Mac 发布

将完整源码包解压到新目录，进入 `miaomory`，运行测试并构建 Codex 和 Claude Code 的 Mac 插件。

```bash
python3 -m unittest discover -s tests -t . -p 'test_*.py'
python3 scripts/build_plugin.py
python3 scripts/build_claude_plugin.py
```

Codex 和 Claude Code 的市场清单分别为 `.agents/plugins/marketplace.json` 和 `.claude-plugin/marketplace.json`，对应构建目录为 `dist/codex-plugin/` 和 `dist/claude-plugin/`。发布这两个市场时需一并提供各自的构建目录。项目的 `.gitignore` 忽略 `dist/`，用 Git 分发市场时需显式纳入所引用的产物。Windows 用户使用源码包里的 `install.ps1` 在本机生成对应版本。

### GitHub 上可复制给 Agent 的安装说明

Mac 和 Windows 各三句（两个都装 / 只装 Claude Code / 只装 Codex），见 [README](../README.md) 的「安装」一节；Agent 按 [INSTALL_FOR_AGENTS.md](../INSTALL_FOR_AGENTS.md) 执行。用户的 Claude Code 接了自己的模型网关或开源模型时，Agent 会先问用户后台整理用哪个模型，再用 `-ClaudeModel` 装上。
