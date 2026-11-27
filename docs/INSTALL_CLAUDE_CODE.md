# 安装 Miaomory（Claude Code 版）

原生 Windows 的安装步骤和本机验证结果见 [Windows 适配与发布说明](WINDOWS_RELEASE.md)。

装好以后，**Claude Code 终端版和 Claude 桌面版的 Code 页都能用**：两边用的是同一套插件、同一份记忆。

## 1. 要求

| 项 | 要求 | 怎么查 |
|---|---|---|
| Claude Code | 2.1.300 以上（实测 2.1.328 终端版、2.1.330 桌面版自带的那份） | `claude --version` |
| 登录 | 终端里的 Claude Code 登录过订阅账号。后台整理记忆用的就是它 | `claude auth status`，看到 `"loggedIn": true` |
| Python | `python3` 3.9 以上（macOS 自带的 3.9 就行） | `python3 --version` |

只装了桌面版、没在终端里用过的话：后台会用桌面版自带的那份 Claude Code，实测它和终端版共用同一份登录。

## 2. 先试用，不改任何设置

```bash
python3 scripts/build_claude_plugin.py --out /tmp/miaomory-trial --trial-home ~/Desktop/miaomory/evals/trial-claude
```
```bash
claude --plugin-dir /tmp/miaomory-trial
```
- 只在这一个终端会话里加载，不写 `~/.claude/settings.json`，不出现在已安装列表里（探测 B 核实过）。
- 记忆写在试用目录里，不碰 `~/.miaomory`。
- 后台整理会真的调 `claude -p`，用你的订阅额度（默认 Haiku 低档，很省）。

## 3. 正式安装

**现在（从本机目录装）**：先打包，再把项目目录当成市场加进来：
```bash
python3 scripts/build_claude_plugin.py
```
```bash
claude plugin marketplace add ~/Desktop/miaomory
```
```bash
claude plugin install miaomory@miaomory
```

**放到 GitHub 以后（一条指令）**：
```bash
claude plugin install miaomory --marketplace <owner>/<repo>
```
或者用脚本，二选一或都装：
```bash
curl -fsSL https://raw.githubusercontent.com/<owner>/<repo>/main/install.sh | bash -s -- claude
```
把最后的 `claude` 换成 `codex` 或 `both`。`--dry-run` 只打印要运行的命令。

装好后新开一个会话（终端或桌面版的 Code 页都行），或者在会话里输入 `/reload-plugins`。

## 4. 第一次用

- **工具权限**：第一次用每个记忆工具时，Claude Code 会问要不要允许，选「以后都允许」。也可以在权限设置里加一条允许规则 `mcp__plugin_miaomory_miaomory__*`。自动模式下一般不会弹。
- **称呼**：第一次对话时它会先问你怎么称呼、想给它起什么名字。
- **快捷指令**（输入 `/miaomory` 就能看到）：

| 指令 | 做什么 |
|---|---|
| `/miaomory:names` | 设置它怎么称呼你、你给它起的名字 |
| `/miaomory:open` | 在访达里打开记忆文件夹 |
| `/miaomory:me` | 它怎么看你 |
| `/miaomory:model [haiku\|sonnet\|opus\|fable] [low\|medium\|high]` | 查看或修改后台整理记忆用的模型和推理强度 |
| `/miaomory:status` | 记忆现在的状态，后台有没有在整理 |

用自然语言说也一样，比如「把记忆整理的模型换成 sonnet」。

## 5. 记忆用的模型

| 模型 | 说明 |
|---|---|
| `haiku` | **默认**，推理强度 `low`。快、便宜，效果够用 |
| `sonnet` | 想更稳选它，额度用得多 |
| `opus`、`fable` | 可以选，不建议：整理记忆用便宜模型不掉分 |

也可以在终端里改：
```bash
PYTHONPATH="$HOME/.claude/plugins/cache/miaomory/miaomory/0.1.0/lib" python3 -m miaomory_claude config claude.model sonnet
```

## 6. 和 Codex 版一起用

两边共用 `~/.miaomory` 这一份记忆：在 Codex 里说过的话，Claude Code 里也知道，反过来也一样。
- 后台整理全机只有一个进程。**谁先拉起谁整理**：Codex 拉起的用 Codex 的模型，Claude Code 拉起的用 Haiku。记忆规则完全一样。
- `/miaomory:status` 会如实显示现在是哪一边在整理。

想分开两份：启动前设环境变量 `MIAOMORY_HOME` 指向另一个目录。

## 7. 要知道的几件事

- **订阅登录有到期日**，用得再多也不会自动续。到期后后台整理会暂停，对话照常在记；开会话时会提醒你一句。在终端里运行 `claude auth login` 后会自动补上。
- 后台整理调用 `claude -p` 时：不加载你的设置、插件、钩子、MCP 服务、CLAUDE.md，不给任何工具，不存会话记录，不进提示词历史。你的 telegram 这类插件不会被多启动一份。
- Claude Code 自带的 auto memory 和 Miaomory 并存，互不影响。你让它「记住」的事会交给 Miaomory。
- 只在 Claude 桌面版的 **Code 页**里能用。普通聊天页不跑 Claude Code 插件。

## 8. 检查

```bash
PYTHONPATH="$HOME/.claude/plugins/cache/miaomory/miaomory/0.1.0/lib" python3 -m miaomory_claude doctor
```
它只运行 `claude --version`、`claude --help`、`claude auth status`，不调模型。会列出：Claude Code 版本、登录状态、记忆模型、后台是谁在整理、上一次开会话带了几片记忆。

## 9. 卸载

```bash
claude plugin uninstall miaomory@miaomory
```
```bash
claude plugin marketplace remove miaomory
```
记忆还在 `~/.miaomory`，不会被删。不想要了可以自己删掉这个文件夹。
