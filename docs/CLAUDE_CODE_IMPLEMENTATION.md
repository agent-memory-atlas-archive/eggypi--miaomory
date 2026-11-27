# Miaomory · Claude Code 插件实现说明 v1

> 2026-11-23 · 照 `docs/CLAUDE_CODE_DESIGN.md`（Fable 5.2 设计）实现。引擎和 Codex 版一行没动（冻结检查盯着）。
> 没有装进你的 Claude Code，没有改 `~/.claude`，没有碰 `~/.miaomory`。

## 1. 结论

- **能用**：终端版 Claude Code（2.1.328）和 **Claude 桌面版 Code 页自带的那份（2.1.330）** 都实测跑通：插件加载、12 片注入完整按序到达、8 个记忆工具和 5 个快捷指令都在、用户的话和回复都记下了。
- **默认模型**：后台整理用 `haiku` + 推理强度 `low`，可以在对话里或用 `/miaomory:model` 改成 `sonnet`、`opus`、`fable`，强度 `low`、`medium`、`high`。
- **测试**：120 项，两个 Python 版本都全过（3 项是要真调模型的探测，默认跳过）。原有的 69 项一项没改。
- **真实探测**：A、B 都跑了，见第 4 节。**修了一个只有桌面版才有的问题**：各片的到达顺序乱（4.3）。
- **评测**：Haiku 低档小批评测阶段一 14 道全对（中文 12/12、英文 2/2），原话核对被拒 1.1%，比 Luna 低档还好一点；成本约是 Luna 的 5 倍（订阅额度内）。见第 5 节。

## 2. 做了什么

| 部分 | 文件 |
|---|---|
| 适配层 | `hosts/claude/miaomory_claude/`：settings、print_model、parts、hooks、prompt_clean、transcript、health、spawn、worker、mcp_server、cli、logs、opener |
| 插件骨架 | `hosts/claude/plugin/`：清单、`.mcp.json`、三个见名知意的钩子脚本、MCP 入口、5 个快捷指令、README |
| 打包 | `scripts/build_claude_plugin.py`：生成 `dist/claude-plugin/`，hooks.json 按 `--parts` 生成，logo 原样取 Codex 版那一张（校验 SHA-256），自检 |
| 市场和安装 | `.claude-plugin/marketplace.json`、`install.sh`（`claude` / `codex` / `both`，`--dry-run`、`--uninstall`） |
| 测试 | `tests/unit/test_claude_frozen.py`、`test_claude_parts.py`、`test_claude_adapter.py`；`tests/smoke/fake_claude`、`test_smoke_claude.py`；`tests/probe/test_probe_claude.py`、`test_probe_claude_e2e.py` |
| 评测 | `evals/run_claude_eval.py`、`evals/compare_claude.py` |
| 文档 | 本文、`docs/INSTALL_CLAUDE_CODE.md` |

## 3. 和设计不一样的地方

| # | 设计 | 实际 | 为什么 |
|---|---|---|---|
| 1 | 5.3.5：各片顺序乱时「不用换，可以试试第 k 片睡 k×30 毫秒」 | **第 k 片等第 k-1 片的进程退出之后才输出、退出**（`parts.wait_turn`、`mark_emitted`） | 探测 B 实测：桌面版自带的 2.1.330 按跑完的先后拼接，拼内容的那个进程最后跑完，第 1 片排到了最后。睡固定时间挡不住等锁的抖动，按顺序退出是确定的。终端版 2.1.328 没这个问题，改了也照样对 |
| 2 | 5.3.3：等锁最多 6 秒 | 10 秒；SessionStart 进程自限 13 秒（登记的超时是 15 秒） | 记忆多时拼内容可能超过 6 秒，等不到的那几片会直接丢 |
| 3 | 5.4：整条开头是 `<system-reminder` 就整轮不记 | 先去掉成对的系统标签；去掉后**还有字**就照记剩下的，没字了才整轮不记 | 宁可多记一句用户的话，也不丢。纯系统提醒照样不记 |
| 4 | 5.4 过滤表 | 另认 `<command-name>/miaomory:` 开头的 | 斜杠命令在钩子里可能是这种写法（C10 没在探测里覆盖到） |
| 5 | 11.3「缺字段不输出」 | 没有 `session_id` 的输入三个钩子都直接退出 | 原来缺会话号时开会话还会注入一份 |
| 6 | 7.6：帮助里没有的可选参数不传 | `--system-prompt-file` 例外：帮助里本来就没列，照传，被拒了才退回 `--system-prompt` | 设计 2.4 写明它存在；本机实测可用 |
| 7 | 第 9 节快捷指令的说明是中文 | 说明（菜单里显示的那一行）用英文，和 Codex 版卡片上的三句一致；正文给模型看，仍是中文 | 你之前定的：引导用英文 |
| 8 | 5.3.6 只说 auth、quota | 限流（rate_limit）也算进 quota 那种状态 | 持续 30 分钟以上的限流，对用户来说就是额度问题 |
| 9 | — | 新加探测专用的 `MIAOMORY_HOOK_DEBUG`：只记钩子收到了哪些字段、长度，不记内容 | 探测 B 用来核实 C10 |
| 10 | — | 内容太长的失败记成 `too_long` 这一类 | 引擎对所有内容原因一视同仁走拆半，类别只进日志 |

## 4. 真实探测（2026-11-23，你同意后跑的）

完整结果在 `tests/probe/REPORT_CLAUDE.md`。

### 4.1 探测 A：真调 `claude -p`（2 次 Haiku，约 $0.0004）
| 项 | 结果 |
|---|---|
| C1 登录 | 终端版已登录，订阅账号（`claude.ai`），**2026-12-13 到期** |
| C2 参数 | 7.1 的全套参数都被接受，没有一个被拒 |
| C3 失败的样子 | 不存在的模型：退出码 1，`is_error: true`，文字「There's an issue with the selected model…」，正确归为「模型不认」 |
| C4 隔离 | `tools`、`mcp_servers`、`skills`、`slash_commands` 都是空的；插件只有 Claude Code 内置的 4 个（agents-md、telemetry、privacy、plugin-authoring），**你的 telegram、swift-lsp 都没加载** |
| C5 痕迹 | `~/.claude/projects` 没多文件，提示词历史没变，设置文件没变；`~/.claude.json` 变的是缓存类的键和 `oauthAccount`（和你平时启动一次一样） |
| C6 模型 | `haiku` 解析到 `claude-haiku-5-5` |
| C7 固定开销 | 系统提示词整个替换后只有约 700 个输入词元，Claude Code 没有另加大段身份说明；一次约 4 到 5 秒 |
| 桌面版 | 桌面版自带的 claude 也是已登录状态，和终端版共用同一份登录 |

### 4.2 探测 B：带着插件开一次无界面会话（每次约 $0.009）
灌了约 2.1 万字合成的中文原话，埋 6 个标记，常驻文件里再埋 1 个。终端版、桌面版各跑过。

| 项 | 结果 |
|---|---|
| C9 分片 | 切成 3 片（9325、9417、8498 字），**每片都原样送到，没有被换成预览**；模型列出了全部 7 个标记 |
| C10 字段 | UserPromptSubmit 和 Stop 都有 `prompt_id`；Stop 有 `last_assistant_message`；SessionStart 有 `source` |
| C11、C12 | 用户的话和回复都记进了临时数据库（会话号带 `claude:`）；MCP 服务继承到了 `MIAOMORY_HOME`；工具全名 `mcp__plugin_miaomory_miaomory__memory_search`，带 `--allowedTools` 时没有被拒 |
| C16 | `~/.claude/settings.json`、`installed_plugins.json`、`known_marketplaces.json` 都没变 |
| 隔离 | 插件列表里只有 miaomory 和 4 个内置的 |

### 4.3 修掉的问题：桌面版里各片顺序乱
- 现象：桌面版自带的 2.1.330 第一次跑，模型看到的顺序是第 2、3 片在前，第 1 片在后。内容一个字没少。
- 原因：这个版本按钩子跑完的先后拼接；12 个进程里第一个拿到锁的去拼内容，它最后跑完。
- 改法：见第 3 节第 1 条。改完后桌面版连跑 3 次、终端版 1 次，送到的顺序都是 1、2、3。另加了单元测试：12 个真实进程连跑 3 轮，有内容的进程退出顺序必须是 1、2、3……
- 有一次模型（探测会话的主模型是 Haiku）漏答了「列出标记」那半个问题，但三片按顺序送到了。所以探测改成按 Claude Code 收到各片的先后判定，模型列的只作参考。

## 5. Haiku 低档小批评测

同一批题、同一把尺子：写记忆用 `claude -p` + Haiku 5.5 低档（走插件自己的引擎和 `ClaudePrintModel`，全套隔离参数）；回答和判分照旧用 GLM 5.3。脚本 `evals/run_claude_eval.py`，结果 `evals/out_haiku_low/`，对比 `python3 evals/compare_claude.py`。

### 5.1 阶段一（2026-11-23 20:02–20:37）：中文 1 个人物 12 道 + 英文 2 道

| | Haiku 低档 | Luna 低档（同一批题） | 之前 GLM 5.3 整理 |
|---|---|---|---|
| 中文 p11（12 道） | **12/12** | 11/12 | 三次 12、11、11 |
| 英文（2 道） | **2/2** | 2/2 | 2/2 |
| 原话核对被拒 | **1.1%**（5/448） | 2.3% | — |
| 「（未整理）」行 | 0 | 0 | — |
| 失败的调用、工具违规 | 0、0 | — | — |

- 成本（Claude Code 本机按公开价估算，订阅不按这个扣钱）：一份英文记忆约 $0.14，一份中文记忆约 $0.25，合计 $0.53。Luna 按 API 价一份英文约 $0.03，所以 **Haiku 贵约 5 倍**，主要是输出多（含思考）。
- 速度：每次调用平均 13 秒、输入约 4000 词元；一份记忆写 15 到 30 分钟（Luna 12 到 23 分钟）。
- Haiku 认出的人物和项目更多：中文那份关系整理调了 40 次（Luna 5 次），条目也多（核对 448 条，Luna 164 条）。
- 样本很小（14 道），只能说明「Haiku 低档不比 Luna 差」，不能当成正式成绩。

### 5.2 阶段二（没跑，等你定）
其余 3 个中文人物 + 10 道英文，估计约 1100 次 Haiku 调用、1 到 1.5 小时、本机估算约 $2。会占你的 Claude 订阅额度（你的命令行登录是 Pro），可能和你自己用 Claude Code 抢额度。

## 6. 没做、要你定的

| # | 事 | 现在的做法 |
|---|---|---|
| 1 | 装进你的 Claude Code | 没装。装的话照 `docs/INSTALL_CLAUDE_CODE.md` 第 3 节，两条命令，随时能卸 |
| 2 | 和 Codex 版共用 `~/.miaomory` | 设计默认共用。装之前可以先用试用目录跑几天 |
| 3 | 记忆工具的权限确认 | 不自动批准；你第一次用时点「以后都允许」 |
| 4 | telegram 等 channel 进来的消息 | 先不记 |
| 5 | 订阅登录 12 月 13 日到期 | 到期后后台整理暂停，开会话会提醒；在终端里 `claude auth login` 就恢复 |
| 6 | 发布到 GitHub | `install.sh` 和市场文件写好了；仓库名、许可证、`dist/` 进仓库这几件发布前再定 |
| 7 | Claude 桌面版的普通聊天页 | 它不跑 Claude Code 插件（没有钩子）。要的话可以另做一个只带记忆工具的桌面扩展，但不会自动记对话 |
| 8 | Claude 桌面版的 Cowork | 没装。Cowork 从你的 claude.ai 账号加载插件（上传或 GitHub 市场），不读 `~/.claude`；它在本机虚拟机里跑 Claude Code，每个会话的目录是 `/sessions/<id>/mnt/…`，看不到 Mac 上的 `~/.miaomory`。照原样上传会得到一份隔离、可能不持久的记忆，而且上传的插件会同步回 Code 页，和本地装的那份重复。要做得另行设计 |

## 7. 改动记录

| 版本 | 日期 | 改了什么 |
|---|---|---|
| 0.1.0 | 2026-11-23 20:51 | 装进你的 Claude Code（user 范围），和 Codex 版共用 `~/.miaomory`。装前配置备份在 `~/Desktop/ClaudeCode配置备份_2026-11-23/` |
| 0.1.1 | 2026-11-23 21:15 | 真实使用里发现：子代理交回的报告（`<agent-message` 开头）被当成用户的话记了一条（m102，已藏起来，没进记忆）。过滤表补上 `<agent-message`、`<side-sessions-event`、`<ci-monitor-event`、`[SYSTEM NOTIFICATION` 开头的、以及方括号开头又写明「NOT USER INPUT」的；`<system-reminder id=…>` 这种带属性的也能剥掉了 |
| —（Codex 版 0.1.6） | 2026-11-23 23:10 | 你要求改 Codex 版：记忆模型改用家族名 `luna`，自动用最新的 Luna。冻结清单 `tests/support/claude_frozen_manifest.json` 按这次改动重新生成（只变了 5 个 Codex 文件和版本号） |
| 0.1.2 | 2026-11-24 00:35 | 桌面版转来的网页评论（`[Artifact comment sent to Claude]` 开头，外面包着两千多字英文说明）只留评论原文，加一句「对网页的评论；位置；选中的内容」。原来整条记下，记事本压长消息时正好丢掉中间的评论、只剩外壳，还让运行时上下文误判成英文提问。已把当晚 4 条（m153、m158、m160、m162）和下午 Codex 网页批注那 3 条（m27、m29、m34）的正文清理成同样的样子，原文备份在 `~/Desktop/ClaudeCode配置备份_2026-11-23/记事本清理前的原文_2026-11-24.json` |
