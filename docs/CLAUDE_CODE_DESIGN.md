# Miaomory · Claude Code 插件设计方案 v1

> 2026-11-23 · 状态：方案，待实现
> 实现人：另一位工程师（Opus 5.5），照本文写代码。
> 这一版的终点：代码写完，不联网的测试全过。**不安装、不发布、不碰 `~/.claude` 和 `~/.miaomory`。** 真实探测和小批评测要你点头才跑（13.2）。

## 目录
- [0. 阅读说明](#0-阅读说明)
- [1. 一页结论](#1-一页结论)
- [2. 核实过的事实](#2-核实过的事实)
- [3. 和 Codex 版逐项对照](#3-和-codex-版逐项对照)
- [4. 架构、目录、共用记忆](#4-架构目录共用记忆)
- [5. 钩子](#5-钩子)
- [6. MCP 服务](#6-mcp-服务)
- [7. 后台模型：`claude -p`](#7-后台模型claude--p)
- [8. 配置](#8-配置)
- [9. 快捷指令](#9-快捷指令)
- [10. 打包和一条指令安装](#10-打包和一条指令安装)
- [11. 测试方案](#11-测试方案)
- [12. 实现顺序](#12-实现顺序)
- [13. 风险与待定问题](#13-风险与待定问题)
- [附录 A. 来源](#附录-a-来源)

---

## 0. 阅读说明

- 记忆的设计、引擎接口、调度、失败处理，以 `docs/DESIGN.md` 和 `docs/IMPLEMENTATION.md` 为准，本文不重复。本文只讲「同一个引擎怎么接到 Claude Code 上」。
- 标注沿用 `DESIGN.md` 0.3：【原样】【宿主适配】【已核实】【待探测】【补规则】。
- **实现和测试全程的硬约束**：
  1. 不改 `src/miaomory/`（引擎）和 `hosts/codex/`（Codex 版）下的任何文件。有测试盯着（11.2）。
  2. 不运行任何会改配置的 `claude` 命令：`plugin install`、`plugin marketplace add`、`mcp add`、`auth login` 等都不跑。
  3. 默认的全部测试不调用真实的 `claude`，不联网，不花额度。
  4. 任何测试、脚本都必须显式设 `MIAOMORY_HOME` 指向临时目录；测试开头断言它不等于 `~/.miaomory`。
  5. 真实探测（11.5、11.6）和评测（11.7）默认跳过，跑之前要用户同意。

---

## 1. 一页结论

**做什么**
- 新增一层 Claude Code 适配 `hosts/claude/`，和 Codex 版并列。引擎一行不动，记忆设计一条不改。
- 三个钩子存消息、带记忆；一个本机 MCP 服务提供工具；一个后台进程按时间整理。和 Codex 版同一套路。
- 后台整理调用本机的 `claude -p`，用**你已经登录的 Claude Code 订阅**，不要 API key。

**记忆用的模型**
- 默认 `haiku`（现在解析到 Haiku 5.5）+ 推理强度 `low`。可选 `sonnet`、`opus`、`fable`；强度可选 `low`、`medium`、`high`。
- Haiku 5.5 支持推理强度（官方表里 low 到 max 都有），本机 2.1.328 满足版本要求。它和 Opus 5.5、Sonnet 5.5 一样关不掉思考，`low` 最接近评测里的「关思考」。
- 在对话里说一句就能改（`memory_settings` 工具），也可以用 `/miaomory:model`。

**和 Codex 版最大的三处不同**
1. **Claude Code 给每个钩子的注入内容设了 1 万字上限，不能调。** 超一个字就整段换成「文件路径 + 前 2000 字预览」。记事本加常驻文件最多约 4.5 万字（中文）到 10 万字（英文）。
   - 办法：开会话时把同一份内容**按行切成最多 12 片，由 12 个并排的 SessionStart 钩子各带一片**。官方文档写明每个钩子单独计数、模型全都收到。
   - 内容、顺序、时机都不变，所以**不算改设计**，只是换了运法。要探测确认（C9）。不行的备选见 5.3.5。
2. **`--bare` 不能用。** 它最省事，但官方写明 bare 模式不读订阅登录，只认 API key。改用 `--safe-mode` 加 `--setting-sources ""` 等一组参数做隔离（7.1）。
3. **没有钩子信任审批，但记忆工具默认会弹权限确认。** 这一版不自动批准（别家这么做出过安全漏洞），让用户第一次用时点「以后都允许」，或加一条允许规则（6.4）。

**共用一份记忆**
- 建议 Codex 版和 Claude Code 版**共用 `~/.miaomory`**：一个人一份记忆，在 Codex 里说过的话，Claude Code 里也知道。这才是给私人助理用的记忆。
- 后台进程全机还是只有一个（同一把锁）。**谁先拉起，就用谁的模型整理**：Codex 拉起的用 Luna，Claude Code 拉起的用 Haiku。记忆规则完全一样，只是换了执笔的模型。
- 这一版做不到「固定用某一边」，因为你正在用的 Codex 版不能动。以后要固定，得升级 Codex 版（13.2 第 4 条）。

**不影响你现在的工作**
- 代码只加在 `hosts/claude/`、`tests/`、`scripts/`、`evals/` 的新文件里。
- 后台调用不加载你的设置、插件、钩子、MCP、CLAUDE.md，不存会话记录。**特别是不会把你的 telegram 插件再启动一份。**
- 真装之前，可以用 `claude --plugin-dir` 只在一个会话里加载，不写任何设置（10.4）。

**最大的不确定**（都要真调一次才知道，见 2.10）
1. 本机命令行版 `claude` 现在的登录是否有效。你平时用的是桌面版，它的登录不一定和命令行版共用（C1）。
2. 12 片注入是否完整、按顺序到达（C9）。
3. 完整的隔离参数组合在 2.1.328 下是否被接受，失败时返回什么（C2、C3）。
4. Haiku 低档整理的效果和成本，没测过（11.7）。

---

## 2. 核实过的事实

官方文档都是 2026-11-23 从 `code.claude.com/docs/en/` 抓取的，地址见附录 A。本机只运行了 `claude --version`、`claude --help`、`claude <子命令> --help`，没有调用模型，没有改配置。

### 2.1 本机环境【已核实】
| 事实 | 来源 |
|---|---|
| 命令行版是 `2.1.328 (Claude Code)`，在 `/opt/homebrew/bin/claude`，npm 全局安装 | `claude --version`、`ls -l` |
| 你现在用的是桌面版：入口 `claude-desktop`，自带另一份 2.1.330，路径在环境变量 `CLAUDE_CODE_EXECPATH` 里 | 本会话的环境变量名 |
| 桌面版会话的子进程环境里有 `ANTHROPIC_BASE_URL`、`CLAUDE_EFFORT=xhigh`、三十多个 `CLAUDE_CODE_*`。后台进程如果原样继承，会带着这些去调 `claude -p` | 同上（只看了变量名和少数非敏感值） |
| 用户设置：`effortLevel: xhigh`，另有按模型的 `modelSettings`；启用了 `telegram`、`swift-lsp` 两个插件；没有用户级钩子 | `~/.claude/settings.json`（只看键和非敏感值） |
| `~/.claude.json` 里有 `oauthAccount`，是订阅账号（Max）。说明命令行版登录过，**现在是否有效没核实** | 只看了键名 |
| 本机二进制里有 `claude-haiku-5-5`、`claude-sonnet-5-5`、`claude-opus-5-5`、`claude-fable-5-2` | 对二进制做字符串搜索 |
| `python3`：`/opt/homebrew/bin` 是 3.14.7，`/usr/bin` 是 3.9.6 | 沿用 `DESIGN.md` 2.1 |

**结论**：后台调用的环境变量必须走白名单，模型和强度每次显式传；代码要兼容 Python 3.9。

### 2.2 插件格式【已核实】
来源：`plugins/manifest-reference.md`、`plugins/components.md`、`plugins/loading.md`；本机 `~/.claude/plugins/marketplaces/claude-plugins-official/` 下的官方插件。

| 事实 | 说明 |
|---|---|
| 清单在 `.claude-plugin/plugin.json`，只有 `name` 必填 | 其余文件都放插件根下，不放 `.claude-plugin/` 里 |
| 有 `displayName` 字段 | 界面上显示的名字 |
| 有 `icon` 字段，值是插件内图片的路径 | **只给 Anthropic 的插件目录网站用，Claude Code 自己不读、不显示。** 没有品牌色、没有卡片提示语这类字段 |
| 默认位置：`hooks/hooks.json`、`.mcp.json`、`skills/<名字>/SKILL.md`、`commands/*.md` | `commands/` 是旧格式，官方建议新插件用 `skills/` |
| 技能和命令的调用名是 `/<插件名>:<名字>` | 例：`/miaomory:open` |
| `${CLAUDE_PLUGIN_ROOT}` 是插件安装目录，每个版本一个目录，升级就变；`${CLAUDE_PLUGIN_DATA}` 是 `~/.claude/plugins/data/<id>/`，卸载时默认删除 | 所以记忆数据不放这里，放 `~/.miaomory` |
| 钩子进程和 MCP 进程的环境里有 `CLAUDE_PLUGIN_ROOT`、`CLAUDE_PLUGIN_DATA`、`CLAUDE_PROJECT_DIR` | |
| 插件的 MCP 工具全名是 `mcp__plugin_<插件>_<服务>__<工具>` | 本版是 `mcp__plugin_miaomory_miaomory__memory_search`。本会话里 telegram 插件的工具名印证了这个格式 |
| 从市场安装的插件被**复制**到 `~/.claude/plugins/cache/<市场>/<插件>/<版本>/`，插件目录之外的文件带不过去 | 插件必须自包含，和 Codex 一样要打包 |
| `plugin.json` 写了 `version` 就把用户钉在这个版本，改了字符串用户才会收到更新 | 每次发布都要改版本号 |
| `userConfig` 可以让用户在界面里填选项 | 本版不用：配置只放 `~/.miaomory/config.json` 一处，免得两处不一致 |
| 插件根下的 `CLAUDE.md` 不会被加载；有顶层 `bin/` 目录的插件 claude.ai 不装 | 本版都不放 |
| `--plugin-dir <目录>`：只在这一个会话里加载，就地读取、不复制，插件 id 是 `<名字>@inline` | 试用和探测都靠它 |
| `claude plugin validate <目录>`：校验清单、钩子文件、MCP 配置 | 打包自检可选用 |

市场文件（`plugins/marketplace-reference.md`、`plugins/install.md`）：
- 放在仓库根的 `.claude-plugin/marketplace.json`，必填 `name`、`owner`、`plugins`。
- 插件在同一个仓库的子目录里时，`source` 写相对路径，必须以 `./` 开头。只有市场是从 git 仓库或本地目录加进来的才行。
- 安装：`/plugin marketplace add owner/repo` 再 `/plugin install 名字@市场`。**也可以一条命令**：`claude plugin install <插件> --marketplace owner/repo`（终端里，要求 2.1.292 以上），或会话里 `/plugin install <插件> --marketplace owner/repo`（2.1.275 以上）。本机 `claude plugin install --help` 里有 `--marketplace`。
- 第三方市场默认不自动更新。

### 2.3 钩子【已核实】
来源：`hooks.md`。

| 问题 | 结论 |
|---|---|
| 插件能不能自带钩子 | 能，`hooks/hooks.json`，外面包一层 `"hooks"`。插件启用后就生效 |
| 要不要审批 | **不要逐个信任。** `/hooks` 只是只读的浏览界面。交互式会话里，要先接受这个文件夹的「工作区信任」对话框，钩子才跑 |
| 钩子收到什么 | 标准输入一个 JSON。公共字段：`session_id`、`transcript_path`、`cwd`、`hook_event_name`、`prompt_id`（这一句用户输入的编号，第一次输入前没有）、`permission_mode`（部分事件有） |
| SessionStart | 额外有 `source`：`startup`、`resume`、`clear`、`compact`、`fork`；可选 `model`。钩子在后台跑，用户可以马上打字，但第一条回复会等钩子跑完 |
| UserPromptSubmit | 额外有 `prompt`（用户原文，粘贴的内容已展开）。默认超时 **30 秒**。超时会丢掉输出 |
| Stop | 额外有 `stop_hook_active`、**`last_assistant_message`（这一轮最终回复的文字）**、`background_tasks`、`session_crons`。官方原话：要这一轮的最终回复就用这个字段，不要读会话记录，因为会话记录是异步写的，钩子触发时可能还没写进去 |
| Stop 什么时候不触发 | 用户打断时不触发；API 出错时触发的是 `StopFailure` |
| 怎么注入 | SessionStart 和 UserPromptSubmit：输出 `{"hookSpecificOutput":{"hookEventName":…,"additionalContext":"…"}}`，或直接输出纯文本。都会成为模型能看到的系统提示 |
| **注入大小上限** | **`additionalContext`、`systemMessage` 和纯文本输出，每个上限 1 万字符。没有任何设置或环境变量能调高。** 超了：全文存到会话目录的文件里，模型只拿到文件路径和前 2000 字预览，而且 Claude Code 不会叫模型去读这个文件 |
| 多个钩子怎么算 | 原话：每个字符串单独计数，「即使同一事件有几个钩子在跑」；几个钩子都返回 `additionalContext` 时，模型「收到全部」 |
| 多个钩子怎么跑 | 同一事件的钩子**并行**跑。输出的先后顺序文档没说 |
| 超时 | `timeout` 单位是秒。默认 600；UserPromptSubmit 默认 30；SessionEnd 共用 1.5 秒 |
| 退出码 | 0 成功；2 是阻断（UserPromptSubmit 会拒掉用户的话，Stop 会让模型继续干）；其他是非阻断错误 |
| 标准输出 | 要输出 JSON 就只能有这一个 JSON 对象，前后不能有别的字 |
| 钩子里拉起后台进程 | 官方有专门一节：后台进程的标准输出和标准错误**必须重定向**，否则钩子自己退出后还要再拖最多 10 秒。并且写明：活要在会话结束后继续的，就「起一个完全分离的进程」 |
| 环境 | 钩子进程继承 Claude Code 的环境（去掉 `OTEL_*`），在会话当前目录下运行 |
| 关掉钩子 | 单次运行可传 `--settings '{"disableAllHooks": true}'` |
| `async: true` | 后台跑，但输出要到下一轮才送达，不能用来注入；`-p` 结束时还会被杀 |

### 2.4 `claude -p`【已核实】
来源：本机 `claude --help`、`headless.md`、`cli-reference.md`。

| 参数 | 作用 | 本机 `--help` 里有吗 |
|---|---|---|
| `-p` | 无界面，跑完就退出。提示词可以从标准输入读，上限 10MB | 有 |
| `--model <别名或全名>` | 选模型 | 有 |
| `--effort <low\|medium\|high\|xhigh\|max>` | 推理强度，盖过设置里的 `effortLevel` | 有 |
| `--system-prompt <文字>`、`--system-prompt-file <文件>` | **整个替换**默认系统提示词 | 前者有；后者帮助里没列，但 `--bare` 的说明里提到，二进制里有，官方文档有 |
| `--output-format json` | 输出一个 JSON：`result` 是回答文字，另有 `session_id`、`total_cost_usd`、用量、按模型的费用明细 | 有 |
| `--json-schema <schema>` | 约束输出，结果在 `structured_output` 字段。本版不用 | 有 |
| `--tools ""` | 不给任何内置工具。不管 MCP 工具 | 有 |
| `--strict-mcp-config` | 只用 `--mcp-config` 给的 MCP 服务；不给就是一个都没有 | 有 |
| `--setting-sources <列表>` | 只读列出的设置来源（user、project、local）。传空就是三个都不读 | 有 |
| `--settings <文件或 JSON>` | 追加一份设置，优先级高于项目和本地设置 | 有 |
| `--safe-mode` | 关掉所有自定义：CLAUDE.md、技能、插件、钩子、MCP、自定义命令和代理、输出风格、自带记忆。**登录、选模型照常。** 组织下发的策略仍然生效 | 有 |
| `--bare` | 最小模式。**「只认 `ANTHROPIC_API_KEY` 或 apiKeyHelper，从不读 OAuth 和钥匙串」** | 有 |
| `--disable-slash-commands` | 关掉所有技能和命令 | 有 |
| `--no-session-persistence` | 不存会话记录，不能恢复。只在 `-p` 下有效 | 有 |
| `--max-turns <n>` | 限制轮数 | 帮助里没列；二进制和官方文档里有 |
| `--fallback-model` | 主模型过载或下线时自动换。和 `--model` 相同会被拒 | 有 |

其他：
- 不加 `--bare` 时，`claude -p` 会像交互式会话一样加载钩子、技能、插件、MCP、自带记忆、CLAUDE.md，而且不弹信任对话框。**所以后台调用必须自己做隔离。**
- 官方说 `--bare` 将来会成为 `-p` 的默认。到那时订阅登录怎么用，文档没说。这是风险（13.1 第 2 条）。
- 成功退出码 0，失败非 0。运行中的失败（比如没登录）作为结果打印在标准输出。被 SIGTERM 杀掉退出码 143。
- `--output-format stream-json --verbose` 时第一条是 `system/init`，列出实际加载的模型、工具、MCP 服务、插件。探测用它验证隔离。

### 2.5 模型和推理强度【已核实】
来源：`model-config.md`。

| 别名 | 现在解析到（Anthropic API / 订阅） |
|---|---|
| `haiku` | Haiku 5.5 |
| `sonnet` | Sonnet 5.5 |
| `opus` | Opus 5.5 |
| `fable` | Fable 5.2 |

- 另有 `default`、`best`、`opusplan`、`sonnet[1m]`、`opus[1m]`，本版不列进可选项。
- 支持推理强度的模型：Fable 系列、Opus 5.5、Sonnet 5.5、**Haiku 5.5**（low 到 max，要求 Claude Code 2.1.293 以上）等。原话：「没列在这里的模型不支持 effort」。Haiku 4.5 不在表里。
- 这四个模型默认强度都是 `medium`。
- **优先级**：环境变量 `CLAUDE_CODE_EFFORT_LEVEL` 最高，然后才是 `--effort`，再是设置。所以后台调用两个都要设，否则用户环境里的值会盖过 `--effort`。
- Opus 5.5、Sonnet 5.5、Haiku 5.5、Fable 都关不掉思考。

### 2.6 登录【已核实】
来源：`authentication.md`、`headless.md`、`cli-reference.md`。

- 订阅登录存在 macOS 钥匙串里（Linux 是 `~/.claude/.credentials.json`）。设了 `CLAUDE_CONFIG_DIR` 就换成另一份。
- 凭证优先级：云厂商变量 → `ANTHROPIC_AUTH_TOKEN` → `ANTHROPIC_API_KEY`（`-p` 下只要有就用）→ apiKeyHelper → `CLAUDE_CODE_OAUTH_TOKEN` → 订阅登录。**所以后台调用的环境里不能带着前面这些变量。**
- `claude auth status`：只读，输出 JSON，已登录退出码 0。有 `authMethod`（`claude.ai` 表示订阅登录）和 `loginExpiresAt`。
- **订阅登录有到期日，用得再多也不会续期**，到期要重新 `/login`。到期后请求报 `Login expired`。
- 桌面版用它自己的 OAuth，不读 `ANTHROPIC_API_KEY` 这类变量。它和命令行版是否共用钥匙串里那份登录，文档没说。

### 2.7 会话记录文件的真实格式【已核实】
只看了结构，没读内容。来源：`~/.claude/projects/*/*.jsonl` 最近 14 个文件，共 4.4 万行，版本 2.1.321 到 2.1.330。

- 一行一个 JSON，顶层 `type` 有二十多种：`user`、`assistant`、`attachment`、`system`、`queue-operation`、`api-request` 等。
- `user` 行：`message.content` 是字符串，或内容块数组（`tool_result`、`text`、`image`）。另有 `promptId`、`origin`、`promptSource`、`isMeta`、`isSidechain`、`isCompactSummary`、`uuid`、`parentUuid`、`timestamp`。
- **不是每条 `user` 都是用户写的。** `origin.kind` 的分布：`human` 520 条，`task-notification` 227 条，`peer` 78 条，没有 `origin` 的 4951 条（工具结果）。
- 字符串内容的开头标签：`<task-notification>` 227 条，`<pasted_content` 69 条，`<artifact-content-authored-by-others` 14 条，`<command-name>` 11 条，`<system-reminder>` 9 条，`<local-command-caveat>`、`<local-command-stdout>` 若干。
- `assistant` 行：内容块有 `thinking`、`tool_use`、`text`；`message.stop_reason` 是 `tool_use` 或 `end_turn`。
- `system` 行的 `subtype`：`stop_hook_summary`、`compact_boundary`、`api_error` 等。
- **钩子注入的内容会被存下来**：`attachment.type = "hook_additional_context"`，里面有 `hookEvent`、`hookName`，`content` 是字符串数组。所以恢复会话时，上次注入的内容还在记录里。

**结论**：不靠会话记录取消息，用钩子输入里的 `prompt` 和 `last_assistant_message`。会话记录只做两件事：兜底找用户消息；恢复会话时查有没有注入过（5.3.4）。

### 2.8 官方插件怎么在钩子里调 `claude`【已核实】
来源：本机 `claude-plugins-official/plugins/security-guidance/hooks/llm.py`（Anthropic 自己写的插件，做的事和我们一样：钩子里起一个内层 `claude` 做一次模型调用）。

| 它的做法 | 我们怎么用 |
|---|---|
| `setting_sources=[]`、`--tools ""`、`--strict-mcp-config`、`--no-session-persistence` | 同样的一组 |
| 内层进程的环境里设 `SECURITY_GUIDANCE_DISABLE=1`。注释：策略可能让这个插件在内层也被启用，它的钩子不能再起一轮 | 等于我们的 `MIAOMORY_INTERNAL=1`，印证这道保险有必要 |
| 有组织下发 MCP 的机器上，`--strict-mcp-config` 会让 `claude` 启动就退出。它的做法：被拒就去掉这个参数重试，改传 `--disallowedTools "mcp__*"`，之后不再传 | 照做（7.6） |
| 清空 `CLAUDE_CODE_OAUTH_TOKEN_FILE_DESCRIPTOR` 等变量。注释：继承来的失效句柄会让内层进程内存暴涨 | 我们用白名单，本来就不传 |
| 注释：把继承来的 OAuth 令牌当 `ANTHROPIC_AUTH_TOKEN` 传给内层，内层可能去续期它并不使用的登录，「可能把用户登出」 | **后台进程活得久，继承来的令牌早过期了，绝不能传** |
| 设 `CLAUDE_CODE_EFFORT_LEVEL`，用别名 `opus`、`sonnet` 选模型 | 同 2.5 |

### 2.9 别家的 Claude Code 记忆插件
由子代理读了源码，没有运行。只取接入方式。

| | Supermemory（`supermemoryai/claude-supermemory@69ddd08`） | mem0（`mem0ai/mem0@f93aba4`，`integrations/claude-code-plugin`） | claude-mem（`thedotmack/claude-mem@29bc1cd`） |
|---|---|---|---|
| 市场 | 仓库根 `marketplace.json`，`"source": "./plugin"` | 同样的写法 | 同样的写法 |
| 取消息 | Stop 用 `last_assistant_message`。它踩过坑：读会话记录时最后一条还没写进去，存下来的总晚一轮 | `prompt` + `last_assistant_message` | — |
| 过滤 | 跳过 `<task-notification>` 开头的；跳过 `claude -p` 会话 | 按 `origin.kind` 和开头标签过滤 | — |
| 慢活 | 在钩子里同步做（只调云端） | **钩子里拉起分离进程**，`start_new_session=True`，和我们一样 | 分离的常驻进程 |
| 本机调模型 | 不调 | 不调 | 用 Agent SDK。隔离：不给工具、`settingSources: []`、`strictMcpConfig`、工作目录关在自己的目录里 |
| 1 万字上限 | 靠内容少，自然不超 | 自己限到 4000 字 | 明确处理：注释写「多一个字就被写到磁盘，模型只拿到约 2KB 的预览，而钩子仍显示成功」。做法是整条整条地丢 |
| 恢复会话 | 不区分 | 都注入 | SessionStart 只配 `startup\|clear\|compact`，**故意不配 `resume`** |
| 工具权限 | 曾用钩子自动批准自己的工具，后来删了：一是上架审核不让，二是出过命令注入漏洞 | 不自动批准；只读工具标 `readOnlyHint` | — |

**学到的**：
- 取消息、分离进程、隔离参数，三家的做法和我们的方案一致。
- 没有一家要注入超过 1 万字，所以**分片注入要自己设计**（5.3）。
- 自动批准自己的工具有前车之鉴，这一版不做。

### 2.10 没能核实、实现时要探测的
探测 A 是真调一次 `claude -p`（11.5），探测 B 是带着插件开一次无界面会话（11.6）。

| 编号 | 要确认什么 | 方案里怎么兜 | 哪个探测 |
|---|---|---|---|
| C1 | 本机命令行版现在登录是否有效；`authMethod` 是不是 `claude.ai`；哪天到期 | 没登录就停在这一步，请用户自己 `claude auth login` | 探测前，`claude auth status` |
| C2 | 7.1 的完整参数组合在 2.1.328、2.1.330 下是否都被接受：`--safe-mode` 配 `-p`、`--setting-sources ""`、`--tools ""`、`--system-prompt-file`、标准输入当提示词 | 可选参数被拒就去掉重试并记住（7.6）；`--system-prompt-file` 不行退回 `--system-prompt` | A |
| C3 | 结果 JSON 的全部字段；失败时的样子和退出码 | 分类只看文字，不依赖字段名。用一个不存在的模型名安全地触发一次失败，不花额度 | A |
| C4 | 隔离是否真的生效：`system/init` 里工具、MCP 服务、插件、技能都是空；用户的 telegram 服务没被启动 | 三道保险不只靠参数（7.3） | A |
| C5 | 不留痕迹：`~/.claude/projects` 下没有这次的会话文件；`~/.claude.json` 哪些键变了；提示词历史没变 | 另设 `CLAUDE_CODE_SKIP_PROMPT_HISTORY=1` | A |
| C6 | `haiku` 实际解析到哪个模型；`low` 是否生效 | 看结果里的模型明细 | A |
| C7 | 每次调用的固定开销（词元、秒数、估算费用）。系统提示词被替换后，Claude Code 还会不会在前面加自己的身份说明 | 省不掉的固定开销，如实记录 | A |
| C9 | **12 片注入**：每片是否原样送到、有没有被换成预览；到达顺序；总量有没有另外的上限 | 每片带编号；不行换 5.3.5 的备选 | B |
| C10 | `UserPromptSubmit` 和 `Stop` 的输入里是否都有 `prompt_id`；用户输入 `/miaomory:open` 时 `prompt` 是原文还是展开后的内容 | `prompt_id` 缺失时自己编号；两种写法都认 | B |
| C11 | 钩子进程是否拿得到 `MIAOMORY_HOME`；桌面版会话里 `python3` 找不找得到 | 找不到就什么都不做、退出 0 | B，以及试用 |
| C12 | MCP 服务是否继承环境变量；`.mcp.json` 的 `env` 里 `${VAR:-}` 写法能不能用；工具全名；默认模式和自动模式下工具调用是否弹确认；`readOnlyHint` 有没有用 | 6.1、6.4 | B，以及试用 |
| C13 | 钩子拉起的分离进程在会话结束后是否存活；它调 `claude -p` 时读不读得到钥匙串 | 进程没了下次钩子会重新拉起并补做 | 试用 |
| C14 | 后台任务通知、其他会话发来的消息、telegram 等 channel 的消息，会不会触发 `UserPromptSubmit`，`prompt` 长什么样 | 按开头标签过滤（5.4） | 试用，看日志 |
| C15 | 桌面版里 `resume` 触发得多频繁；恢复时上次注入的内容是否还在模型眼前 | 5.3.4 的标记检查 | 试用 |
| C16 | `--plugin-dir` 会不会在 `~/.claude` 留下持久改动 | 探测 B 前后比对文件 | B |
| C17 | 额度用完、内容被挡时的具体报错文字 | 没法安全触发，从日志里收集后补进 7.5 的字样表 | 真实使用 |

---

## 3. 和 Codex 版逐项对照

### 3.1 直接复用，不改
| 复用什么 | 说明 |
|---|---|
| 引擎 `src/miaomory/` 全部 | `MemoryEngine` 的收、读、后台接口；`BackgroundModel` 接口 `complete(system, user, *, task) -> str` |
| 数据目录的布局、数据库表、状态格式 | **一个字节都不变。** 你在用的 Codex 版后台进程会读写同一份 |
| 调度规则（`DESIGN.md` 4.6） | 按会话分段、等轮次结束、按原定时间补做、提前记账、复盘前先记账 |
| 失败处理（4.7） | 暂时性失败什么都不写、稍后重试；内容原因走拆半、未整理 |
| 钩子的规矩（6.5.2） | 先查防自触发；永远退出 0；输出要么空要么一行 JSON；8 秒自限；不调模型、不联网 |
| 后台进程的做法（4.4） | 全机单例、文件锁、分离启动、没活自己退出、不强制保持唤醒 |
| MCP 协议实现 | 标准库手写 JSON-RPC |
| 原样的工具说明和参数 | `memory_search`、`memory_get` 照评测代码；`remember`、`forget`、`memory_explain` 照 v1 文档 |
| 2.5 节加的功能 | `memory_settings`、`memory_open_folder`、第一次见面问称呼（24 小时一次） |

### 3.2 不同的地方
| # | 项 | Codex 版 | Claude Code 版 | 为什么 |
|---|---|---|---|---|
| 1 | 开会话注入 | 一个钩子，`additionalContextLimit: 0` 不限大小 | 12 个钩子各带一片，每片不超过 9500 字 | 1 万字上限调不了（2.3） |
| 2 | 恢复会话 | 五种来源都注入 | `resume`、`fork` 先查会话记录里有没有注入过，有就不再注入 | 桌面版恢复会话很频繁，每次重带两万词元太浪费；上次注入的内容还在记录里（2.7） |
| 3 | 轮次编号 | 钩子给的 `turn_id` | 钩子给的 `prompt_id` | 字段名不同，作用一样 |
| 4 | 钩子信任 | 用户要在 `/hooks` 里逐个信任，改了要重新信任 | 没有这一步 | 2.3 |
| 5 | 工具权限 | `.mcp.json` 里设免确认 | 默认会弹确认，不自动批准 | 6.4 |
| 6 | 工具全名 | `mcp__miaomory__…` | `mcp__plugin_miaomory_miaomory__…` | 2.2 |
| 7 | 后台调用 | `codex exec`，系统提示词经 `-c developer_instructions` 传，要做 TOML 转义 | `claude -p`，系统提示词写进文件，用 `--system-prompt-file` 传 | 不用转义；整个替换默认提示词，比 Codex 更接近评测时的输入结构 |
| 8 | 隔离手段 | `--ignore-user-config` 加一串 `--disable` | `--safe-mode`、`--setting-sources ""` 等（7.1） | 命令不同 |
| 9 | 能力探测 | `codex features list` | 解析 `claude --help` 里有哪些参数 | 没有对应的命令 |
| 10 | 模型表 | 读 `~/.codex/models_cache.json` | 没有本机模型表。可选项写死四个别名，另允许 `claude-` 开头的全名 | |
| 11 | 输出模式 | `plain` 默认，`schema` 可选 | 只做 `plain` | 评测用的就是自由 JSON；`--json-schema` 是靠工具调用实现的，多一轮，行为不同。需要时再加 |
| 12 | 过滤宿主消息 | 「app-generated」请求、网页批注 | 后台任务通知、系统提醒、本地命令输出等标签（5.4） | 宿主不同，发的东西不同 |
| 13 | 卡片提示语 | 插件卡片上三句英文 | 五个斜杠命令（第 9 节） | Claude Code 没有卡片提示语 |
| 14 | logo | 清单 `interface.logo`，界面上显示 | 清单 `icon`，只有上架目录网站才显示 | 2.2 |
| 15 | 宿主自带的记忆 | Codex 的默认关 | **Claude Code 的 auto memory 默认开，而且索引文件也叫 `MEMORY.md`** | 宿主补充里加一句分工说明（5.6）；不替用户关 |
| 16 | 配置 | `model.name`、`model.reasoning_effort`、`codex.*` | 新增 `claude.*` 一节；`model.call_timeout_sec`、`model.max_calls_per_day` 两项共用 | 两个宿主各用各的模型设置，每天上限是同一个数 |
| 17 | 整理不动时的提示 | 没有 | 开会话时用 `systemMessage` 提醒用户一句（5.3.6） | 订阅登录会到期（2.6），而桌面版会话不受影响，用户察觉不到 |
| 18 | 版本号 | 清单版本 = 引擎 `VERSION` | 清单版本 = `miaomory_claude.PLUGIN_VERSION` | 不动引擎，两个插件各自升版本 |

### 3.3 `IMPLEMENTATION.md` 2.5 节那些真实使用中修过的问题
| Codex 版修了什么 | Claude Code 版怎么办 |
|---|---|
| 在对话里改记忆模型 | 同样做，另加 `/miaomory:model` |
| 打开记忆文件夹 | 同样做，另加 `/miaomory:open` |
| 钩子要让人看得出用途 | 保留三个见名知意的脚本名、中文总说明、`statusMessage` |
| 第一次见面问称呼 | 同样做。提醒时间记在共用的数据库里，所以两个宿主合起来 24 小时只问一次 |
| 宿主自己发的请求被当成用户的话 | 5.4 的过滤表。认不出的原样记，日志里只记类型和数量，试用后按日志补 |
| 网页批注里的附加说明 | Claude Code 没有这个格式。对应的是去掉消息里夹带的系统标签（5.4） |
| 打包自检 | 同样做，检查项更多（10.1） |

---

## 4. 架构、目录、共用记忆

### 4.1 目录结构
全部是新文件。
```
hosts/claude/
├── miaomory_claude/                 Claude Code 适配层（Python 3.9+，只用标准库）
│   ├── __init__.py                  PLUGIN_VERSION = "0.1.0"
│   ├── __main__.py、cli.py          hook / mcp / worker [--once] / doctor / models / config / open
│   ├── settings.py                  读配置、数据目录、找 claude、现在几点（第 8 节）
│   ├── hooks.py                     三个钩子的处理（第 5 节）
│   ├── parts.py                     开会话内容的切片和分片协议（5.3）
│   ├── prompt_clean.py              过滤、清理宿主附加的内容（5.4）
│   ├── transcript.py                会话记录兜底；恢复时查标记（5.3.4）
│   ├── print_model.py               ClaudePrintModel（第 7 节）
│   ├── health.py                    整理不动时的提示（5.3.6）
│   ├── spawn.py、worker.py          拉起、运行后台进程
│   ├── logs.py、opener.py           和 Codex 版同源
│   └── mcp_server.py                第 6 节
└── plugin/                          插件骨架
    ├── .claude-plugin/plugin.json
    ├── .mcp.json
    ├── hooks/hook.py                薄入口
    ├── hooks/session_start_load_memory.py、user_prompt_save_and_recall.py、stop_save_reply.py
    ├── mcp/server.py                薄入口
    ├── skills/{names,open,me,model,status}/SKILL.md
    └── README.md
scripts/build_claude_plugin.py       打包到 dist/claude-plugin/，生成 hooks/hooks.json，复制 lib 和 logo，自检
.claude-plugin/marketplace.json      Claude Code 的市场文件（第 10 节）
install.sh                           一条指令安装（第 10 节）
tests/support/paths_claude.py        把 src/ 和 hosts/claude/ 加进路径
tests/unit/test_claude_adapter.py、test_claude_parts.py、test_claude_frozen.py
tests/smoke/fake_claude、test_smoke_claude.py
tests/probe/test_probe_claude.py、test_probe_claude_e2e.py
evals/run_claude_eval.py、compare_claude.py
docs/CLAUDE_CODE_IMPLEMENTATION.md、INSTALL_CLAUDE_CODE.md   实现后写
```

**和 Codex 适配层的代码关系**：`miaomory_claude` 自包含，不 import `miaomory_codex`。`logs.py`、`opener.py`、`spawn.py`、`worker.py`、`mcp_server.py` 从 Codex 版抄过来再改。
- 理由：Codex 版正在被真实使用，这一版不碰它，风险最小。代价是约四五百行重复。
- 防走样：`test_claude_frozen.py` 里有「同源检查」，`logs.py`、`opener.py` 把包名替换后必须和 Codex 版逐字节相同。
- 以后两边都稳定了，再抽成公共包（13.3）。

### 4.2 共用一份记忆
**建议：共用 `~/.miaomory`。** 想分开的人可以设环境变量 `MIAOMORY_HOME`。

| 问题 | 做法 |
|---|---|
| 两个宿主同时在写消息 | 和 Codex 版多会话并发一样：SQLite WAL，编号全局自增。Claude Code 的会话号前面加 `claude:`，方便以后区分来源，引擎把它当普通字符串 |
| 记账 | 按会话分段，两边的对话不会搅在一批里 |
| 后台进程 | 两个适配层用**同一把锁** `run/worker.lock`，任何时刻只有一个。只有它写记忆文件 |
| 用哪个模型 | **谁拉起的用谁的**。Codex 钩子拉起的进程用 `codex exec` 和 `model.name`；Claude Code 钩子拉起的用 `claude -p` 和 `claude.model`。它会把两边没整理的对话一起整理 |
| 用户怎么知道现在是谁在跑 | Claude Code 版的进程拿到锁后写 `run/worker.json`（进程号、宿主、模型、强度、启动时间），退出时删掉。锁被占着而这个文件不存在或进程号对不上，就是 Codex 版在跑。`memory_status`、`memory_settings`、`doctor` 都如实显示 |
| 每天调用上限 | 计数在数据库里，两边合起来算，默认 300 次 |
| 称呼、助理的名字 | 只有一份。两个入口是同一个助理 |
| 配置文件 | 同一个 `config.json`，各用各的小节。写的时候**只做定点修改**（8.2），不把对方的键冲掉 |
| 版本兼容 | 旧的 Codex 后台进程带的是旧引擎代码，所以这一版**不改表结构、不改状态格式**。新状态只往 `kv` 里加键，并且旧代码看不到这些键也不出错 |

**这样做的后果，要说清楚**：
- 今天如果先开的是 Codex，整天都是 Luna 在整理，包括你在 Claude Code 里说的话；反过来就是 Haiku。
- 你在 Claude Code 里说「把记忆模型换成 sonnet」，改的是 `claude.model`。如果当下是 Codex 版的进程在跑，要等下次轮到 Claude Code 拉起时才生效。工具的回答里会照实说。
- 额度也是谁整理扣谁的。

### 4.3 进程
和 `DESIGN.md` 4.4 相同，只是每次开会话多了 12 个瞬时的钩子进程。它们同时启动，只有一个真正去拼内容，其余的只读文件（5.3）。

---

## 5. 钩子

### 5.1 登记
`hooks/hooks.json` 由打包脚本生成（12 个条目手写容易错）。形状：
```json
{
  "description": "Miaomory 长期记忆。① 开会话时带上你的长期记忆（内容较长，分成 12 片各带一段）；② 你每发一句话，先找出相关记忆，再把这句话记下来；③ 每一轮结束，把回复记下来。都只读写本机的 ~/.miaomory，不调模型、不联网；记忆的整理在后台用你自己登录的 Claude Code 做。",
  "hooks": {
    "SessionStart": [
      { "matcher": "startup|resume|clear|compact|fork",
        "hooks": [
          { "type": "command",
            "command": "python3 \"${CLAUDE_PLUGIN_ROOT}/hooks/session_start_load_memory.py\" --part 1 --of 12",
            "timeout": 15, "statusMessage": "Miaomory：带上你的长期记忆" },
          { "…": "--part 2 到 --part 12，其余相同" }
        ] }
    ],
    "UserPromptSubmit": [
      { "hooks": [ { "type": "command",
          "command": "python3 \"${CLAUDE_PLUGIN_ROOT}/hooks/user_prompt_save_and_recall.py\"",
          "timeout": 10, "statusMessage": "Miaomory：找出相关记忆，并记下这句话" } ] }
    ],
    "Stop": [
      { "hooks": [ { "type": "command",
          "command": "python3 \"${CLAUDE_PLUGIN_ROOT}/hooks/stop_save_reply.py\"",
          "timeout": 10, "statusMessage": "Miaomory：记下这一轮的回复" } ] }
    ]
  }
}
```
- 用带引号的 shell 写法，和官方插件一致。
- 12 条命令的参数各不相同，不会被当成重复的钩子合并。
- 只登记三个事件。不用 `async`（输出送不到当前这一轮）。不登记 `SessionEnd`（只有 1.5 秒）、`StopFailure`、`PreCompact`。

### 5.2 共同的规矩
照 `DESIGN.md` 6.5.2，六条都保留。防自触发的检查顺序：
1. 环境变量 `MIAOMORY_INTERNAL=1`；
2. 输入里的 `cwd` 在 `<数据目录>/run/exec-cwd` 之下（和 Codex 版用同一个目录，两边的后台调用互相都认）；
3. `MIAOMORY_DISABLE=1`，或配置里 `enabled` 是 `false`；
4. `cwd` 命中 `capture.exclude_cwd`。

任何一条成立就退出码 0、不输出。

和 Codex 版不同的一条：**允许输出 `systemMessage`，但只在 5.3.6 那一种情况下。** 其余仍然绝不输出 `decision`、`continue`，绝不用退出码 2。

### 5.3 SessionStart：分片注入

#### 5.3.1 要带的内容
和 Codex 版完全一样：`engine.session_context(now, with_notebook=…, host_note=…)` 返回的整段文字。顺序是三段说明（含常驻文件）、宿主补充、记事本。

实测的大小（用引擎在临时目录里量的）：
| 部分 | 最多多少字 |
|---|---|
| 三段说明的固定文字 | 848 |
| 常驻文件 | 各文件上限合计 10500，加包装约 450 |
| 宿主补充 | 约 1100；要问称呼时再加约 250 |
| 记事本（上限 2 万词元） | 纯中文约 3.08 万字；纯英文约 8.44 万字 |
| **合计** | **中文约 4.5 万字，英文约 9.8 万字** |

光是常驻文件写满时，不带记事本也会超过 1 万字。所以分片不是可有可无。

#### 5.3.2 怎么切
`parts.split(text, limit=9500) -> List[str]`：
- **按行切，贪心装填**，一行不拆成两片。只有单独一行就超过上限时才硬切。
- 长度按 **UTF-16 编码单元**数：`len(s.encode("utf-16-le")) // 2`。Claude Code 是 JavaScript 写的，表情符号这类字符在它那里算两个。
- 上限取 9500，留 500 的余量。每片开头加一行编号，这一行也算在 9500 里。
- 编号行：`[miaomory-context v1 gen=<6 位十六进制> part <k>/<总片数>]`。第 2 片起再加一句「（接上一部分，按编号顺序读）」。
- 编号行是适配层加的，不属于设计原文。它同时是 5.3.4 查「注入过没有」的标记，所以**用纯 ASCII**，免得会话记录里被转义后搜不到。
- 登记了 12 片，容量约 11.4 万字，大于最坏情况。万一仍不够（比如以后上限变了），就从记事本**最早**的行丢起，直到装得下，并把开头那句「更早的 N 条超出上限没有带上」的条数改对。绝不丢最新的。

**为什么不算改设计**：带的字一个不少，顺序不变，都在会话开头、第一条回复之前到达，会话内不变。只多了每片一行编号。

#### 5.3.3 12 个进程怎么配合
12 个钩子并行启动，要保证只拼一次、各拿各的那一片。目录：`<数据目录>/run/ctx/<会话号的 sha1 前 16 位>/`，里面有 `lock`、`manifest.json`、`part-<k>.txt`。

第 k 个进程：
```
拿 lock 的排他锁（最多等 6 秒，等不到就退出 0、不输出）
m = 读 manifest.json
如果 m 不存在，或 k 已经在 m.claimed 里，或 m 拼好超过 10 秒，或 m.source 和这次的不同：
    内容 = build()                       # 见下
    parts = split(内容)
    写 part-1…part-n；m = {gen: 新的, built_at: 现在, source, total: n, claimed: [k]}
否则：
    m.claimed 加上 k，写回
放锁
如果 k ≤ m.total：输出第 k 片；否则不输出
```
- 一次事件里，第一个拿到锁的进程发现没有可用的清单，就去拼；其余 11 个看到刚拼好的清单、自己的编号还没被领，就直接用。
- 下一次事件来时，每个编号都已被领过，第一个进程必然重拼。**靠「编号已被领」判断是新的一次事件**，不靠时间，所以紧挨着的两次事件（比如开会话后马上 `/clear`）也不会串。
- 任何一个进程都能当拼的那个，不依赖第 1 片成功。
- 清单和分片文件都是先写临时文件再改名。目录权限 0700，文件 0600。里面是遮过密钥的记忆内容。
- 每次拼的时候顺手删掉 7 天前的 `run/ctx/*`。

`build()` 做的事（只有拼的那个进程做，一次）：
1. 初始化数据目录。
2. 看后台进程在不在，不在就拉起。
3. `inject.session_context` 为假：返回空。
4. `source` 是 `resume` 或 `fork`：做 5.3.4 的检查，注入过就返回空。
5. 拼宿主补充；需要时加「第一次见面」那一段，并记下提醒时间。
6. `engine.session_context(...)`。

#### 5.3.4 恢复会话时不重复注入【宿主适配】
- `startup`、`clear`、`compact`：照常注入。压缩之后前面的内容没了，要重新带。
- `resume`、`fork`：先看 `transcript_path` 指的文件里，**最后一个 `compact_boundary` 之后**有没有 `miaomory-context v1` 这个字样。有就不注入，没有就注入。
- 做法：把文件按字节打开（`mmap`），用 `rfind` 找两个 ASCII 字符串，不解析 JSON。会话记录的格式再变，只要钩子注入的内容还存在文件里，这个办法就有效。
- 出任何错（文件不存在、读不了），按「没注入过」处理，照常注入。宁可多带，不可不带。
- 配置 `inject.on_resume`：`auto`（默认，上面的做法）、`always`、`never`。

**这条为什么不算改设计**：设计要求「会话开头拼一次，会话内不变」。恢复的是同一个会话，上次拼的那份还在上下文里。

#### 5.3.5 探测不通过时的备选
| 情况 | 换成什么 | 算改设计吗 |
|---|---|---|
| 各片都到了但顺序乱 | 不用换。每片有编号，记事本自己带日期和时间。可以让第 k 片先睡 `k × 30` 毫秒再输出试试 | 不算 |
| 多个钩子的内容被合起来算上限，或总量另有上限 | **用 mod**：插件里加一个 JS 模块，在 `prompt.context` 事件（官方：「每个对话一次，随第一条消息发送的上下文」）里用 `$.process.run` 调 `python3 … context`（标准输出上限 4MiB），把整段作为一个块返回。要求 Claude Code 2.1.290 以上；组织管控的机器上可能被内置的守卫跳过；块的大小上限文档没写，也要探测 | 不算 |
| mod 也不行 | 只带装得下的部分：常驻文件完整带，记事本从最早的丢起。等于把记事本上限从 2 万词元降到约 3 千到 6 千词元 | **算。** 要你同意，并且先评测 |

#### 5.3.6 整理不动时提醒用户【宿主适配】
- 后台进程连续遇到 `auth`（没登录、登录过期）或 `quota`（额度用完）这两类暂时性失败时，写 `run/health.json`：`{"state": "auth" 或 "quota", "since": 时间}`。恢复后改回 `ok`。
- 开会话时，拼内容的那个进程读它。状态不是 `ok`、已经持续 30 分钟以上、24 小时内没提醒过，就在**第 1 片的输出里加 `systemMessage`**（这个字段是给用户看的，模型看不到）：
  - `auth`：「Miaomory：后台整理暂停了，Claude Code 的登录过期或没有登录。对话照常在记。在终端里运行 claude auth login 后会自动补上。」
  - `quota`：「Miaomory：后台整理暂停了，Claude Code 的额度用完了。对话照常在记，额度恢复后会自动补上。」
- 配置 `inject.health_notice` 可关。

### 5.4 UserPromptSubmit
输入：
```json
{ "session_id": "…", "transcript_path": "…", "cwd": "…", "permission_mode": "default",
  "hook_event_name": "UserPromptSubmit", "prompt_id": "…", "prompt": "上周二老周来的时候我们吃了什么？" }
```
处理，顺序不能换（同 `DESIGN.md` 6.5.4）：
1. `prompt` 去掉首尾空白后为空：结束。
2. `sid = "claude:" + session_id`；`tid = prompt_id`，没有就用 `auto-<毫秒时间戳>`。
3. **不是用户写的**（见下表「整轮不记」）：`engine.ignore_turn(sid, tid)`，结束，不输出。
4. `prompt = clean_prompt(prompt)`。
5. 先算运行时上下文，再关掉旧轮次、存这句话、开新轮次。
6. 看后台进程在不在。
7. 输出 `additionalContext`：`<运行时上下文>…</运行时上下文>`。它最多一千八百来字，远低于 1 万。

**过滤和清理**（`prompt_clean.py`）【宿主适配】：
| 情况 | 怎么认 | 怎么办 |
|---|---|---|
| 后台任务通知 | 开头是 `<task-notification` | 整轮不记 |
| 系统提醒、本地命令的输出 | 整条开头是 `<system-reminder`、`<local-command-stdout`、`<local-command-caveat` | 整轮不记 |
| Miaomory 自己的快捷指令 | 开头是 `/miaomory:`，或前 200 字里有 `[Miaomory 快捷指令]` | 整轮不记。这是操作，不是用户说的话 |
| 别的会话、队友发来的消息 | 开头是 `<teammate-message`、`<peer-message` | 整轮不记 |
| channel 进来的消息（telegram 等） | 开头是 `<channel ` | **先整轮不记**，等你定（13.2 第 6 条） |
| 用户的话里夹着系统标签 | 中间有成对的 `<system-reminder>…</system-reminder>`，或 `<artifact-content-authored-by-others/>` | 去掉这些标签和里面的内容，其余照记 |
| 粘贴的内容 | `<pasted_content …>` | 原样记。是用户给的 |
| 其他斜杠命令 | 开头是 `/` | 原样记 |
| 认不出的 | — | 原样记 |

- 表里的标签来自本机会话记录的统计（2.7）。它们会不会真的进到钩子里，要试用才知道（C14）。
- 被整轮不记的，日志里只记一行「类型 + 数量」，不记内容。试用后按日志补这张表。
- 和 Codex 版一样：只剔除不是用户写的东西，记忆规则不变。

### 5.5 Stop
输入：
```json
{ "session_id": "…", "transcript_path": "…", "cwd": "…", "permission_mode": "default",
  "hook_event_name": "Stop", "prompt_id": "…", "stop_hook_active": false,
  "last_assistant_message": "那天去的是牛车水的……", "background_tasks": [], "session_crons": [] }
```
处理：
1. `tid = prompt_id`，没有就取这个会话里最近一个还开着的轮次；都没有就结束。
2. 这一轮被标成「不记」：结束。
3. 这一轮的用户消息不在库里：用 `transcript.py` 从会话记录里找这一轮的用户消息补存。找不到就**结束，不存回复**。
   - 和 Codex 版不同。理由：Claude Code 里有很多不是用户发起的轮次（后台任务回来了、定时唤醒），它们的回复没有配对的用户消息，存下来只是噪音。
4. `last_assistant_message` 非空：存。同一轮、同样的正文只存一次。
5. 关闭这一轮。看后台进程在不在。
6. **不输出任何东西。**

- 一句用户的话可能引出几次 Stop（后台任务回来后模型又说了一段）。每次的回复正文不同，会各存一条，都挂在同一轮下。
- 用户打断时 Stop 不触发。这一轮由同一会话的下一句话，或 120 分钟超时来关闭。和 Codex 版一样。

`transcript.py` 的兜底解析：找 `type == "user"`、`origin.kind == "human"`（没有 `origin` 字段的旧版本退回「`message.content` 是字符串」）、`promptId` 等于这一轮编号的最后一行。整段包在异常处理里。

### 5.6 宿主补充的文字
`HOST_NOTE`，接在三段说明后面。前九条照 Codex 版，只换工具全名；后两条是新加的。
```
# 记忆工具（宿主补充）
- 上面说的 memory_search、memory_get，在这里的全名是 mcp__plugin_miaomory_miaomory__memory_search、mcp__plugin_miaomory_miaomory__memory_get。下面提到的工具，全名都是 mcp__plugin_miaomory_miaomory__ 加工具名。
- （remember、memory_explain、forget、密码不能记、memory_settings、称呼、怎么看我、memory_open_folder：这八条和 Codex 版逐字相同，只把括号里的全名换掉）
- 用户问记忆现在的状态、后台有没有在整理时，调用 memory_status。
- 这里说的记忆、MEMORY.md、memory/ 下的文件，指的是 Miaomory 长期记忆，由后台的整理员维护，你不要直接读写它的文件。Claude Code 自带的 auto memory 是另一套，照它自己的规则用。用户让你记住的事，一律调用 remember 交给 Miaomory。
```
`ONBOARD_NOTE` 和 Codex 版相同，只换工具全名。

---

## 6. MCP 服务

### 6.1 登记（`.mcp.json`）
```json
{
  "mcpServers": {
    "miaomory": {
      "command": "python3",
      "args": ["${CLAUDE_PLUGIN_ROOT}/mcp/server.py"]
    }
  }
}
```
- 服务名 `miaomory`，在 `/mcp` 里显示为 `plugin:miaomory:miaomory`。
- `MIAOMORY_HOME`、`MIAOMORY_DISABLE` 靠继承环境拿到。如果探测发现不继承（C12），就给它加一个 `env`，写上 `"MIAOMORY_HOME": "${MIAOMORY_HOME:-}"`。空字符串按「没设」处理，现有的 `settings.home()` 本来就是这样写的。

### 6.2 协议
照抄 Codex 版。`initialize` 返回的 `instructions` 相同，末尾加一句「问记忆状态时调 memory_status」。`MIAOMORY_INTERNAL=1` 或被禁用时，`tools/list` 返回空。

### 6.3 工具
八个。前七个和 Codex 版相同，每个加上 `annotations`。
| 工具 | 和 Codex 版的差别 | `annotations` |
|---|---|---|
| `memory_search`、`memory_get`、`memory_explain` | 无 | `readOnlyHint: true` |
| `remember`、`forget` | 无 | `readOnlyHint: false, destructiveHint: false`（遗忘是软删除） |
| `memory_settings` | 参数 `model`：`haiku`、`sonnet`、`opus`、`fable`，或 `claude-` 开头的全名；`reasoning_effort`：`low`、`medium`、`high`。改的是 `claude.model`、`claude.effort`。回答里说明现在是哪一边在整理（4.2） | `readOnlyHint: false, destructiveHint: false` |
| `memory_open_folder` | 无 | 同上 |
| `memory_status`（新） | 无参数。返回：记了多少条、多少条还没整理、后台进程在不在、是哪个宿主哪个模型在跑、今天调了几次、下一个到点的流程、有没有在等重试以及原因类别。**不含任何消息正文** | `readOnlyHint: true` |

`memory_status` 是运维用的，不属于记忆设计。加它是因为 Claude Code 没有界面能看到后台的状态，而订阅登录会过期。

### 6.4 工具权限
Claude Code 默认模式下，MCP 工具调用要用户确认。一个插件没有办法在清单里给自己的工具免确认。
- **默认做法**：不自动批准。用户第一次调用每个工具时选「以后都允许」；或者在 `/permissions` 里加一条允许规则 `mcp__plugin_miaomory_miaomory__*`（官方文档里给的插件工具规则写法）。安装说明里写清楚。
- 自动模式下由分类器决定，一般不弹。你平时用的就是自动模式。
- `claude -p` 这类没人能点确认的场合：启动时加 `--allowedTools "mcp__plugin_miaomory_miaomory__*"`，或用上面那条规则。
- **不做**：用 PreToolUse 钩子自动批准自己的工具。Supermemory 这么做过，后来删了（2.9）。
- 要不要让安装脚本代加规则，见 13.2 第 3 条。

---

## 7. 后台模型：`claude -p`

`print_model.py` 里的 `ClaudePrintModel`，实现 `complete(system, user, *, task) -> str`。另有 `name`、`last_usage`、`tool_violations`，和 `CodexExecModel` 对齐，评测脚本可以通用。

### 7.1 命令行
```
<claude> -p
  --model <claude.model，默认 haiku>
  --effort <claude.effort，默认 low>
  --system-prompt-file <数据目录>/run/prompts/<task>-<内容 sha256 前 12 位>.txt
  --output-format json
  --tools ""
  --strict-mcp-config
  --disable-slash-commands
  --setting-sources ""
  --settings '{"disableAllHooks":true}'
  --safe-mode
  --no-session-persistence
  [claude.extra_args…]
```
- **材料**（评测里的「用户内容」）从标准输入写进去，命令行上没有，`ps` 看不到。
- **系统提示词**写进文件。文件名带内容的哈希，同一段提示词只写一次；权限 0600。它是固定文字，不含用户数据。
- 工作目录：`<数据目录>/run/exec-cwd`（空目录）。
- **不带位置参数。** `--tools` 是可变参数，后面如果跟着位置参数会被它吞掉。
- 不传 `--fallback-model`：过载时宁可稍后重试，也不悄悄换成更贵的模型。
- 不传 `--max-turns`：没有工具，本来就只有一轮；而且这个参数本机帮助里没列。
- 不用 `--json-schema`（3.2 第 11 条）。
- `claude.load_user_settings` 为真时（给用 apiKeyHelper 或公司网关的用户），去掉 `--setting-sources ""`。其余不变。

### 7.2 环境变量
**不继承全部，只传白名单。**
| 类别 | 变量 |
|---|---|
| 照传 | `HOME`、`PATH`、`USER`、`LOGNAME`、`LANG`、`LC_*`、`TMPDIR`、`SHELL`、`TZ`、`CLAUDE_CONFIG_DIR`、`XDG_CONFIG_HOME`、各种 `*_PROXY`（大小写都认）、`NODE_EXTRA_CA_CERTS`、`SSL_CERT_FILE`、`NODE_USE_SYSTEM_CA` |
| 显式设 | `MIAOMORY_INTERNAL=1`；`CLAUDE_CODE_EFFORT_LEVEL=<强度>`；`CLAUDE_CODE_SKIP_PROMPT_HISTORY=1`；`CLAUDE_CODE_MAX_RETRIES=<claude.max_retries，默认 2>`；`DISABLE_AUTOUPDATER=1` |
| **绝不传**（默认） | 所有 `ANTHROPIC_*`、所有 `CLAUDE_CODE_*`（上面显式设的除外）、`CLAUDECODE`、`CLAUDE_EFFORT`、`CLAUDE_PLUGIN_*`、`CLAUDE_PROJECT_DIR`、`AWS_*` 等 |

- `CLAUDE_CODE_MAX_RETRIES` 设小的理由：`claude` 自己默认重试 10 次，一次调用可能拖很久。我们有自己的重试节奏（1、5、15、60 分钟）。
- `claude.auth_env` 设成 `inherit` 时（给只用 API key 或云厂商的用户，**没测过**），额外照传 `ANTHROPIC_API_KEY`、`ANTHROPIC_BASE_URL`、`CLAUDE_CODE_USE_*`、`CLAUDE_CODE_OAUTH_TOKEN`、`AWS_*`、`ANTHROPIC_DEFAULT_*_MODEL`。这时整理按 API 计费，`doctor` 里会提醒。

### 7.3 各项要求怎么满足
| 要求 | 做法 |
|---|---|
| **不让 Miaomory 自己的钩子再触发** | 三道，互不依赖。① 插件根本不加载：`--safe-mode`；`--setting-sources ""`（用户级启用的插件记在用户设置里，不读就没有）；`disableAllHooks`。② 子进程环境里有 `MIAOMORY_INTERNAL=1`，钩子、MCP 服务、拉起后台进程的函数，第一件事都查它。③ 工作目录是专用的 `run/exec-cwd`，钩子查输入里的 `cwd`。组织下发的插件和钩子在 safe 模式下仍会生效，②③ 管的就是这种情况 |
| 不加载用户的设置、插件、MCP、CLAUDE.md、自带记忆 | `--safe-mode`、`--setting-sources ""`、`--strict-mcp-config`、`--disable-slash-commands`；工作目录是空的 |
| **不启动用户的 MCP 服务** | 同上。这一条对你很具体：你启用了 telegram 插件，它是一个收消息的机器人进程。后台每调一次就多起一份的话，会抢消息 |
| 不执行任何工具 | `--tools ""` 加上没有 MCP。模型的输出只被当作 JSON 解析，从不被执行。结果里 `num_turns` 大于 1，或 `permission_denials` 不空，就记一次 `tool_violation`（结果照用，出现在 `memory_status` 里） |
| 模型和强度 | 每次显式传 `--model`、`--effort`，并设 `CLAUDE_CODE_EFFORT_LEVEL`。绝不跟着用户的默认走（你的默认是 xhigh） |
| 不在会话列表里留记录 | `--no-session-persistence`；`CLAUDE_CODE_SKIP_PROMPT_HISTORY=1` |
| 用订阅登录，不要 API key | 不加 `--bare`；环境里不带任何 `ANTHROPIC_*`，`claude` 自己去读钥匙串 |
| 超时 | `model.call_timeout_sec`，默认 240 秒。到了杀掉整个进程组 |
| 并发 | 后台进程单例、串行，任何时刻最多一个 `claude -p` |

### 7.4 怎么取结果
1. 从标准输出里找最后一行能解析、且 `type == "result"` 的 JSON。
2. `is_error` 为假、`result` 非空：返回 `result` 的文字。引擎自己做 JSON 提取和三次重试。
3. `last_usage` 归一成 `{input_tokens, cached_input_tokens, output_tokens, cost_usd, model}`：取自 `usage`（`cache_read_input_tokens` 记为缓存命中）、`total_cost_usd`、`modelUsage` 的键。`total_cost_usd` 是 Claude Code 在本机估算的，不是账单。

### 7.5 失败怎么分类
规则和 `DESIGN.md` 6.6.4 相同：认得出的按字样分，认不出的打一次探路调用。字样表放在一处，来自官方的错误信息页；探测和真实使用后补。

| 顺序 | 情况 | 归类 |
|---|---|---|
| 1 | 找不到 `claude`、启动失败 | 暂时性 `unavailable` |
| 2 | 超时 | 暂时性 `timeout` |
| 3 | 退出码 0，`result` 为空 | 内容原因 `json` |
| 4 | 报「unknown option」且点名了某个**可选**参数 | 去掉它重试，记进能力缓存（7.6）。点名的是必需参数：暂时性 `unavailable`，日志写明版本太旧 |
| 5 | 模型不认：`is not a recognized model id`、`Model … not found`、`issue with the selected model`、`is not available with the`、`does not support this model`、`restricted by your organization` | 换 `claude.fallback` 里的下一个；都不行则暂时性 `unavailable` |
| 6 | 登录：`Not logged in`、`Please run /login`、`Login expired`、`Authentication required`、`Invalid API key`、`OAuth token`、`401`、`Could not resolve authentication method`、`account is on hold` | 暂时性 `auth`，写 `health.json` |
| 7 | 额度和限流：`You've hit your`（session、weekly、各模型的 limit）、`Usage credits`、`Credit balance is too low`、`spend limit`、`Request rejected (429)`、`temporarily limiting requests` | 暂时性 `quota` 或 `rate_limit`，写 `health.json` |
| 8 | 网络和服务端：`API Error: 500`、`529`、`Overloaded`、`high load`、`timed out`、`No response from API`、`Stream idle timeout`、`Connection`、`Unable to connect`、`Socket is closed`、`SSL certificate`、`proxy` | 暂时性 `network` |
| 9 | 内容被挡：`violate our Usage Policy`、`unable to respond to this request`、`can't help with this`、`safeguards flagged`、`blocked by content filtering` | 内容原因 `filter` |
| 10 | 太长：`Prompt is too long`、`Input is too long`、`Request too large`、`output token maximum` | 内容原因。引擎会走拆半那条路，正好对症 |
| 11 | 其余认不出的 | 探路调用。探路成功判为内容原因，探路也失败判为暂时性。结果缓存 60 秒 |

第 6、7 条在第 9 条前面：没登录和额度用完绝不能被误判成内容原因，否则会把对话写成「（未整理）」，永久丢掉整理的机会。

### 7.6 找 `claude`、能力缓存
- 找可执行文件的顺序：`MIAOMORY_CLAUDE_BIN` → 配置 `claude.bin` → `PATH` 里的 `claude` → `~/.local/bin/claude`、`/opt/homebrew/bin/claude`、`/usr/local/bin/claude`、`~/.claude/local/claude` → 后台进程启动时环境里的 `CLAUDE_CODE_EXECPATH`（桌面版自带的那份，最后才用）。
- 第一次调用前跑 `claude --version` 和 `claude --help`，缓存到 `cache/claude_caps.json`（24 小时，按路径区分）。从帮助文字里看有哪些参数。
- **必需**：`-p`、`--model`、`--output-format`、`--system-prompt`、`--tools`，以及 `--safe-mode` 和 `--setting-sources` 至少有一个。缺了就不调用，报暂时性 `unavailable`，`doctor` 里说明要升级。
- **可选**（帮助里没有就不传；传了被拒就去掉重试并记进缓存）：`--effort`、`--strict-mcp-config`（被拒时改传 `--disallowedTools "mcp__*"`）、`--disable-slash-commands`、`--no-session-persistence`、`--settings`、`--safe-mode`、`--system-prompt-file`（退回 `--system-prompt`）。
- 后台进程启动时，以及之后每小时，跑一次 `claude auth status`（只读、不调模型，用 7.2 的环境）。退出码非 0 就直接按 `auth` 处理，不白白发起调用。
- 后台进程启动时扫一眼 `~/.claude/settings.json`（只看键）：有 `apiKeyHelper`，或 `env` 里有 `ANTHROPIC_BASE_URL`、`ANTHROPIC_API_KEY`、`CLAUDE_CODE_USE_*`，而 `claude.load_user_settings` 是假，就**停下不整理**，在 `doctor` 和 `memory_status` 里说明。道理同 `DESIGN.md` 9.1 第 15 条：不把对话发到你平时不用的去处。你的机器上没有这些。

---

## 8. 配置

### 8.1 新增的项
文件还是 `~/.miaomory/config.json`。
```json
{
  "claude": {
    "bin": "",
    "model": "haiku",
    "effort": "low",
    "fallback": ["sonnet"],
    "system_channel": "file",
    "load_user_settings": false,
    "auth_env": "stored-login",
    "max_retries": 2,
    "extra_args": []
  },
  "inject": { "on_resume": "auto", "health_notice": true }
}
```
| 项 | 默认 | 说明 |
|---|---|---|
| `claude.model` | `haiku` | 见 8.3 |
| `claude.effort` | `low` | `low`、`medium`、`high` |
| `claude.fallback` | `["sonnet"]` | 只在首选模型「不认」时用，过载时不用 |
| `claude.system_channel` | `file` | `file`：`--system-prompt-file`；`arg`：`--system-prompt`；`inline`：和材料一起走标准输入 |
| `claude.load_user_settings` | `false` | 7.1 |
| `claude.auth_env` | `stored-login` | 7.2 |
| `inject.on_resume` | `auto` | 5.3.4 |
| `inject.health_notice` | `true` | 5.3.6 |

- 共用、含义不变的项：`enabled`、`timezone`、`capture.*`、`inject.*` 其余各项、`schedule.*`、`model.call_timeout_sec`、`model.max_calls_per_day`。
- Claude Code 版**不读** `model.name`、`model.reasoning_effort`、`model.fallback`、`codex.*`。
- 环境变量：`MIAOMORY_HOME`、`MIAOMORY_DISABLE`、`MIAOMORY_INTERNAL`、`MIAOMORY_NO_SPAWN`、`MIAOMORY_TEST_MODE`、`MIAOMORY_TEST_NOW` 含义不变。新增 `MIAOMORY_CLAUDE_BIN`。

### 8.2 写配置的规矩
Codex 版的写法是「默认值和文件合并后整个写回」。两个适配层共用一个文件，这样写会把自己的默认值写进去、越写越多。
- Claude Code 版**只做定点修改**：读原文件（不存在就是 `{}`），只改要改的那一两个键，先写临时文件再改名。
- 第一次运行时文件不存在，**不写默认配置**。默认值只在内存里。
- 有测试：一份 Codex 版写出的配置，经 Claude Code 版改模型之后，除了 `claude` 一节，其余逐字节不变。

### 8.3 记忆用的模型
| 模型 | 定位 | 建议 |
|---|---|---|
| `haiku` | 快、便宜 | **默认** |
| `sonnet` | 日常主力 | 想更稳选它，额度用得多 |
| `opus` | 复杂推理 | 可以选，不建议。评测表明整理用便宜模型不掉分 |
| `fable` | 最强 | 同上 |

- 也接受 `claude-` 开头的全名，比如钉死某个版本。别的一律拒绝，什么都不改。
- 不列进可选项：`default`、`best`、`opusplan`、带 `[1m]` 的。
- `python3 -m miaomory_claude models` 列出这四个和当前设置。

---

## 9. 快捷指令

对应 Codex 版插件卡片上的三句提示语，另加两个。都做成技能（官方建议的新格式），**全部设 `disable-model-invocation: true`**：只有用户输入时才触发，不占每个会话的上下文。

| 指令 | 文件 | 做什么 |
|---|---|---|
| `/miaomory:names` | `skills/names/SKILL.md` | 设置怎么称呼你、给它起什么名字 |
| `/miaomory:open` | `skills/open/SKILL.md` | 在访达里打开记忆文件夹 |
| `/miaomory:me` | `skills/me/SKILL.md` | 它怎么看你、在它眼里你是什么样的人 |
| `/miaomory:model [模型] [强度]` | `skills/model/SKILL.md` | 查看或修改记忆用的模型和推理强度 |
| `/miaomory:status` | `skills/status/SKILL.md` | 记忆现在的状态，后台有没有在整理 |

文件的样子（以 `model` 为例）：
```markdown
---
description: 查看或修改 Miaomory 后台整理记忆用的模型和推理强度
argument-hint: "[haiku|sonnet|opus|fable] [low|medium|high]"
disable-model-invocation: true
---
[Miaomory 快捷指令]
用户想查看或修改后台整理记忆用的模型和推理强度。参数：$ARGUMENTS
调用 memory_settings 工具（全名 mcp__plugin_miaomory_miaomory__memory_settings）。参数为空就不带参数调用，把当前设置和可选项告诉用户；有参数就按参数改，然后简短告诉用户改好了。
```
- 正文第一行固定是 `[Miaomory 快捷指令]`，钩子靠它认出这一轮是操作，不记（5.4）。
- `names`、`me` 的正文取 Codex 版 `HOST_NOTE` 里对应的那两句。
- 技能里不执行任何 shell 命令，只让模型调 MCP 工具，所以不需要 `allowed-tools`。
- 用户用自然语言说也一样管用（宿主补充里写了什么时候调哪个工具）。

---

## 10. 打包和一条指令安装

### 10.1 打包
`python3 scripts/build_claude_plugin.py [--out DIR] [--parts 12] [--trial-home DIR]`，生成 `dist/claude-plugin/`：
1. 复制 `hosts/claude/plugin/`。
2. 把 `src/miaomory` 和 `hosts/claude/miaomory_claude` 复制进 `lib/`。
3. **把 `hosts/codex/plugin/assets/miaomory.png` 原样复制到 `assets/miaomory.png`**。logo 只有这一个来源。
4. 按 `--parts` 生成 `hooks/hooks.json`。
5. `--trial-home`：试用版。在每条钩子命令前加 `MIAOMORY_HOME="<目录>"`，`.mcp.json` 的 `env` 里也写上。数据落在试用目录，不碰 `~/.miaomory`。

清单 `.claude-plugin/plugin.json`：
```json
{
  "name": "miaomory",
  "displayName": "Miaomory",
  "version": "0.1.0",
  "description": "Personal Agent memory: remembers what you say and the preferences you never spell out — top-tier 93% on the LongMemEval benchmark, 95% on native Chinese tests, no extra bill, private on your machine.",
  "author": { "name": "miaomory" },
  "license": "UNLICENSED",
  "keywords": ["memory", "long-term memory", "personal agent", "记忆", "长期记忆"],
  "icon": "./assets/miaomory.png"
}
```
- 钩子、MCP、技能都在默认位置，清单里不用写。
- 不写 `engines`：旧版本的 Claude Code 见到这个字段会拒收整个清单。版本要求由 `doctor` 检查（建议 2.1.300 以上）。
- `homepage`、`repository`、`license` 发布前再填（13.2 第 7 条）。

**打包自检**（不过就报错，坏版本到不了安装那一步）：
- `lib/` 里的代码能加载；清单版本等于 `miaomory_claude.PLUGIN_VERSION`。
- `hooks.json` 能解析；SessionStart 下正好 `--parts` 条，编号 1 到 N 不重不漏；每条命令指向的脚本存在；`${CLAUDE_PLUGIN_ROOT}` 都在双引号里。
- `assets/miaomory.png` 存在，并且和 Codex 版那张的 SHA-256 相同。
- 五个技能的文件头能解析，都有 `disable-model-invocation: true`，正文第一行是标记。
- 没有顶层 `bin/`，没有根下的 `CLAUDE.md`，没有指向插件目录之外的路径。
- 两个包的源码里没有网络库的导入。
- 设了 `MIAOMORY_RUN_CLAUDE_VALIDATE=1` 时，另外跑 `CLAUDE_CONFIG_DIR=<临时目录> claude plugin validate dist/claude-plugin`。默认不跑。

### 10.2 市场文件
仓库根新建 `.claude-plugin/marketplace.json`：
```json
{
  "name": "miaomory",
  "owner": { "name": "miaomory" },
  "description": "Miaomory: long-term memory for your personal agent.",
  "plugins": [
    { "name": "miaomory", "source": "./dist/claude-plugin",
      "description": "Personal Agent memory that remembers you.", "category": "productivity" }
  ]
}
```
- 和 Codex 的 `.agents/plugins/marketplace.json` 并存，互不影响。一个仓库同时是两边的市场。
- 相对路径要求打包产物在仓库里。现在 `dist/` 被 `.gitignore` 排除了。**发布时**把规则改成只放行 `dist/claude-plugin/` 和 `dist/codex-plugin/`，并提交打包产物。这一版不改。
- 这个文件现在放进项目没有副作用：没人把这个目录加成市场，Claude Code 就不会读它。

### 10.3 一条指令（以后放到 GitHub 之后；这一版只写好，不发布）
**不用脚本**：
```bash
claude plugin install miaomory --marketplace <owner>/<repo>
```
```bash
codex plugin marketplace add <owner>/<repo> && codex plugin add miaomory@<Codex 市场名>
```
在 Claude Code 会话里也可以：`/plugin install miaomory --marketplace <owner>/<repo>`。

**用脚本，二选一或都装**：`install.sh`。
```bash
curl -fsSL https://raw.githubusercontent.com/<owner>/<repo>/main/install.sh | bash -s -- claude
```
把最后的 `claude` 换成 `codex` 或 `both`。

脚本做的事：
| 步骤 | 内容 |
|---|---|
| 参数 | `claude`、`codex`、`both`。不给参数：只装了一个就装那个；两个都装了、又是在终端里，就问一句；否则打印用法 |
| 检查 | `python3` 不低于 3.9；对应的命令存在；Claude Code 低于 2.1.292 时改用两步（先 `marketplace add` 再 `install`） |
| Claude Code | 上面那条命令，然后 `claude plugin list` 确认。打印下一步：新开会话或 `/reload-plugins`；第一次用工具时点「以后都允许」；`/miaomory:status` 看状态 |
| Codex | 上面那两条命令。打印：去 `/hooks` 里信任三个钩子 |
| 选项 | `--dry-run` 只打印要运行的命令；`--uninstall` 卸载（不删 `~/.miaomory`） |

规矩：**脚本只调用两个宿主自己的命令，不直接编辑任何配置文件。** 两边都装时，提醒一句「两边共用同一份记忆，谁先启动谁整理」。

### 10.4 安装前先试用（不改任何设置）
```bash
python3 scripts/build_claude_plugin.py --out /tmp/miaomory-trial --trial-home ~/Desktop/miaomory/evals/trial-claude
```
```bash
claude --plugin-dir /tmp/miaomory-trial
```
- 只在这一个终端会话里加载。不写 `~/.claude/settings.json`，不出现在已安装列表里（C16 确认）。
- 数据在试用目录里，不碰 `~/.miaomory`。
- 后台进程会真的调 `claude -p`，用的是你的额度。

---

## 11. 测试方案

### 11.1 总则
- 只用标准库 `unittest`。`/usr/bin/python3`（3.9.6）和 Homebrew 的 3.14 各跑一遍。
- 分六层。前四层默认都跑，后两层默认跳过。
- 现有的 69 项测试必须照旧（68 项通过、1 项探测跳过），一项不改。

**每一层怎么保证不影响你现在的 Codex 和 Claude Code**：
| 层 | 调真实的 `claude` 吗 | 花额度吗 | 读写哪里 | 怎么保证不碰你的东西 |
|---|---|---|---|---|
| 单元 | 不 | 不 | 临时目录 | `MIAOMORY_HOME`、`MIAOMORY_CLAUDE_BIN`（假的）、`CLAUDE_CONFIG_DIR`、`CODEX_HOME` 都指向临时目录；`MIAOMORY_NO_SPAWN=1` |
| 冻结检查 | 不 | 不 | 只读 | 只算哈希 |
| 对照 | 不 | 不 | 临时目录 | 现有测试，不动 |
| 冒烟 | 不（假 `claude`） | 不 | 临时目录 | 同单元。结尾断言：`~/.miaomory` 的状态没变；`~/.claude/settings.json`、`~/.claude/plugins/installed_plugins.json`、`known_marketplaces.json` 的修改时间和大小没变；`~/.codex/sessions` 文件数没变 |
| 探测 A、B | **是** | 是，很少 | 数据在临时目录 | 见 11.5、11.6。不装插件、不改设置、不存会话。Claude Code 会照常更新它自己的统计（`~/.claude.json` 里的启动次数之类），和你平时每次启动一样 |
| 小批评测 | **是** | 是，较多 | `evals/out_haiku_low/` | 每份记忆一个独立的数据目录；`claude -p` 带全部隔离参数。会和你平时的使用抢额度，分阶段跑（11.7） |

### 11.2 冻结检查（`test_claude_frozen.py`）
- `src/miaomory/` 和 `hosts/codex/` 下每个文件的 SHA-256，和一份记录好的清单相同。清单在动手实现前生成。这是「引擎和 Codex 版一行没动」的证据。
- 同源检查：`miaomory_claude/logs.py`、`opener.py` 把包名换回去后，和 Codex 版逐字节相同。
- 提示语检查：`HOST_NOTE` 里从 Codex 版照搬的那八条，去掉括号里的工具全名后逐字相同。

### 11.3 单元测试
| 组 | 检查什么 |
|---|---|
| 命令行 | 7.1 的每一项都在；没有位置参数；`--tools` 后面紧跟着空字符串；系统提示词文件的内容等于传入的 `system`；材料只出现在标准输入里 |
| 环境变量 | 把父环境塞满 `ANTHROPIC_BASE_URL`、`ANTHROPIC_AUTH_TOKEN`、`CLAUDE_CODE_EFFORT_LEVEL=xhigh`、`CLAUDE_CODE_OAUTH_TOKEN_FILE_DESCRIPTOR`、`CLAUDECODE`、`AWS_PROFILE`：子进程里一个都没有；`MIAOMORY_INTERNAL=1`、`CLAUDE_CODE_EFFORT_LEVEL=low` 在。`auth_env=inherit` 时该有的有 |
| 能力缓存 | 假 `claude` 的帮助里去掉 `--safe-mode`：不传它，其余照常。两个隔离参数都没有：不调用，报暂时性。可选参数被拒：去掉重试，第二次调用不再传 |
| 失败分类 | 7.5 的十一条逐条覆盖。重点：没登录和额度用完判为暂时性，不写任何文件；「Prompt is too long」判为内容原因；探路的两种结果；`auth`、`quota` 会写 `health.json`，恢复后改回 |
| 模型设置 | 四个别名和 `claude-` 全名接受，其余拒绝且不改文件；常驻的后台进程不重启就用上新设置；首选不认时换备选 |
| 配置共用 | 8.2 的逐字节测试；文件不存在时不写默认配置 |
| 切片 | 随机生成中英混排、带表情、带超长行的文字：每片 UTF-16 长度不超过 9500；去掉编号行后各片按顺序拼起来等于原文；没有一行被拆开（超长行除外）；片数超过登记数时丢的是最早的记事本行，条数提示正确 |
| 分片协议 | 12 个进程同时启动：只拼了一次；各自输出自己的那片；紧接着第二次事件：重拼，`gen` 不同，没有混片。拼的那个进程中途被杀：其余的等不到就安静退出。内容只需要 3 片时：第 4 到 12 个不输出 |
| 恢复 | `resume`：记录里有标记不注入；标记在最后一个 `compact_boundary` 之前则注入；文件不存在则注入；`fork` 同 `resume`；`compact`、`clear`、`startup` 总是注入；`inject.on_resume` 的三个取值 |
| 钩子 | 四种防自触发；坏输入、空输入、缺字段都退出 0 且不输出；`prompt_id` 缺失时自己编号；Stop 在没有配对用户消息时不存回复；同一轮两次 Stop 存两条；输出是一行合法 JSON |
| 过滤 | 5.4 表里每一行各一个例子；认不出的原样记；日志里没有正文 |
| 健康提示 | 状态 `auth` 持续 30 分钟：第 1 片带 `systemMessage`；24 小时内第二次不带；`ok` 时不带；可关 |
| MCP | 协议；八个工具；`annotations`；`memory_status` 的输出里没有任何消息正文（塞一条带特殊字样的消息进去，断言输出里搜不到）；内部标记时工具列表为空 |
| 后台进程 | 单例；锁被另一个进程占着时不拉起、`memory_status` 显示「另一边在跑」；`worker.json` 的写和删 |
| 打包 | 10.1 的自检项逐条；故意弄坏一项就报错 |
| 不联网 | 扫 `hosts/claude/miaomory_claude` 的源码 |

### 11.4 冒烟测试（`test_smoke_claude.py`）
用打包出来的 `dist/claude-plugin/` 和假 `claude`。步骤照 `DESIGN.md` 7.4 的 S1 到 S20 改写，把输入换成 Claude Code 的字段。另加：
| 步 | 做什么 | 通过标准 |
|---|---|---|
| K1 | 开会话：12 个 SessionStart 脚本同时跑 | 记忆很少时只有第 1 片有输出；灌进超过记事本上限的中文用户原话后，输出 4 到 5 片，每片不超过 9500，去掉编号行拼起来等于 `engine.session_context()` 的输出 |
| K2 | 第 2 天 `resume` 同一个会话，会话记录里写着标记 | 12 个都不输出 |
| K3 | 记账 | 假 `claude` 收到的参数、环境、系统提示词文件、标准输入都符合 7.1、7.2。其余断言同 S9（流水、条目、索引卡、密码没进任何记忆文件） |
| K4 | **两个宿主共用**：同一个数据目录里，用 Codex 版的钩子脚本存一轮，再用 Claude Code 版的存一轮，然后跑 Claude Code 版的后台进程 | 两个会话各记各的账，都由假 `claude` 整理；消息编号不重复 |
| K5 | 另起一个进程占着 `worker.lock`，再触发 Claude Code 的钩子 | 没有拉起新的后台进程；`memory_status` 显示另一边在跑 |
| K6 | 假 `claude` 的没登录模式 | 没有新的流水，没有「（未整理）」；`health.json` 是 `auth`；30 分钟后的 SessionStart 带提醒。切回正常后补记成功，状态恢复 |
| K7 | 假 `claude` 的递归模式：回答之前先用继承来的环境跑一次插件的 UserPromptSubmit 钩子 | 钩子自己退出，没有多存消息 |
| K8 | 发 `/miaomory:open` 和一条 `<task-notification>` 开头的消息 | 都没存；紧接着的 Stop 也不存回复 |
| K9 | 隔离检查 | 11.1 表里冒烟那一行的断言 |

**假 `claude`**（`tests/smoke/fake_claude`，可执行的 Python 脚本）：
| 调用 | 行为 |
|---|---|
| `--version` | 打印 `2.1.328 (Claude Code)` |
| `--help` | 打印一份固定的帮助，列出 7.6 的全部参数。可用设置去掉其中几个 |
| `auth status` | 打印 `{"loggedIn": true, "authMethod": "claude.ai"}`，退出 0；没登录模式下退出 1 |
| `-p …` | 记下参数、环境变量名（只有 `MIAOMORY_INTERNAL`、`CLAUDE_CODE_EFFORT_LEVEL` 记值）、标准输入、系统提示词文件的内容。按系统提示词开头判断任务，用现有的 `tests/support/fake_brain` 算出回答。打印一行结果 JSON：`{"type":"result","subtype":"success","is_error":false,"num_turns":1,"result":"…","session_id":"fake","total_cost_usd":0.0001,"usage":{…},"modelUsage":{"claude-haiku-5-5":{}},"permission_denials":[]}` |
| 其他 | 退出码 2 |

- 设置从 `<数据目录>/fake_claude.json` 读。和假 codex 同一个道理：环境变量走白名单，传不过来。
- 故障模式：`offline`、`block_marker`、`garbage`、`slow`、`recurse`（同假 codex），加上 `not_logged_in`、`limit`、`model_unknown`、`unknown_flag:<参数名>`、`too_long`。失败时退出码 1，结果 JSON 里 `is_error` 为真、`result` 是对应的官方报错文字。

### 11.5 探测 A：真调 `claude -p`（默认跳过）
`tests/probe/test_probe_claude.py`，设了 `MIAOMORY_RUN_CLAUDE_PROBE=1` 才跑。
- **第 0 步**（不花额度）：用 7.2 的环境跑 `claude auth status`。没登录就停下，报告「需要你运行 claude auth login」。
- **第 1 步**（不花额度）：用一个不存在的模型名跑一次，看失败时结果的样子和退出码（C3）。
- **第 2 步**（一次 Haiku 调用）：系统提示词里藏一个随机口令，材料是「把口令原样填进 JSON」。命令行就是 7.1 的全套，只把输出格式换成 `stream-json --verbose`，好看到 `system/init`。
- 报告写进 `tests/probe/REPORT_CLAUDE.md`：C2 到 C7 每项的结果；固定开销多少词元、几秒、估算多少钱；前后比对 `~/.claude/projects` 下有没有这次的会话文件，`~/.claude.json` 哪些**键**变了（不记值）。
- 内容和用户数据无关。数据目录是临时目录。

### 11.6 探测 B：带着插件开一次无界面会话（默认跳过）
`tests/probe/test_probe_claude_e2e.py`，设了 `MIAOMORY_RUN_CLAUDE_E2E=1` 才跑。不安装，靠 `--plugin-dir`。约 3 次 Haiku 调用。

准备：临时数据目录里预先灌进合成的用户原话，灌到记事本上限（中文约 3 万字，会切成 4 到 5 片），每隔约 4000 字埋一个 `NONCE-<序号>-<随机串>`，常驻文件里也埋一个。

命令：
```
MIAOMORY_HOME=<临时目录> MIAOMORY_NO_SPAWN=1 \
claude -p --plugin-dir dist/claude-plugin \
  --model haiku --effort low \
  --setting-sources "" --no-session-persistence --tools "" \
  --allowedTools "mcp__plugin_miaomory_miaomory__*" \
  --output-format stream-json --verbose --include-hook-events \
  "按出现的先后，列出你在上下文里看到的所有 NONCE- 开头的标记；再调用一次 memory_search 查「老周」，把工具的全名告诉我。"
```
- **`--setting-sources ""` 必须带**：不加载你启用的 telegram 等插件，不跑你的任何钩子。
- **`MIAOMORY_NO_SPAWN=1` 必须带**：不拉起后台进程。
- `--tools ""`：不给命令行、读写文件这些内置工具，只留插件的记忆工具。
- 工作目录是临时目录。

要看的：
| 对应 | 看什么 |
|---|---|
| C9 | 模型列出的标记齐不齐、顺序对不对；事件流里每片的长度；有没有哪片被换成了文件路径 |
| C10 | 钩子收到的输入（由钩子写进临时目录的调试文件，只在探测模式下写）：`prompt_id`、`last_assistant_message`、`source` |
| C11、C12 | 临时数据库里存下了这一轮的用户消息和回复；`system/init` 里工具的全名；工具调用有没有被拒 |
| C16 | 前后比对 `~/.claude/settings.json`、`~/.claude/plugins/` 下各记录文件的修改时间 |
| 隔离 | `system/init` 的插件列表里只有 `miaomory`，MCP 服务里没有 telegram |

结果写进 `tests/probe/REPORT_CLAUDE.md`。按结果决定：分片够不够，还是换 5.3.5 的备选。

### 11.7 小批真实评测（默认不跑）
目的：看 Haiku 低档整理的效果和成本，和 Luna 低档、GLM 整理的成绩同一把尺子比。

- 脚本 `evals/run_claude_eval.py`，照 `evals/run_codex_eval.py` 写：
  - 写记忆：`MemoryEngine` + `ClaudePrintModel`，默认 `--model haiku --effort low`。调度开关取 r12a。
  - 回答和判分：照搬评测代码，GLM 5.3，和之前完全相同。
  - 题：同一批。中文合成题 4 个人物 48 道；英文 LongMemEval-S 每个题型 2 道共 12 道，随机种子不变。
  - 每份记忆一个数据目录，在 `evals/out_haiku_low/_work/` 下（已被 `evals/.gitignore` 排除）。
  - `--workers` 默认 4。Codex 那次是 8，但 `claude` 进程更占内存。
  - 遇到「You've hit your … limit」：**立刻停下**并说明，不要像原脚本那样每 30 秒重试半小时。做完的题可以续跑。
- `evals/compare_claude.py`：和 `compare.py` 同样的表。成本用每次调用返回的 `total_cost_usd` 相加（本机估算，订阅不按这个扣钱），不用价目表。
- **分阶段**，每一阶段要你点头：
  | 阶段 | 内容 | 大约多少次调用 | 看什么 |
  |---|---|---|---|
  | 一 | 中文 1 个人物（12 道）+ 英文 2 道 | 约 220 | 原话核对被拒比例、「（未整理）」行数、失败的调用、每次的词元和秒数、估算成本。和 Luna 那次（被拒 2.3%，0 行未整理）差得远就先停 |
  | 二 | 其余 3 个人物 + 英文 10 道 | 约 780 | 正确率：对比 Luna 的 47/48 和 12/12 |
- 提醒：这会占你的 Claude 订阅额度。跑的时候你自己在用 Claude Code，可能更早撞到额度上限。建议挑你不用的时段。
- 结论写进 `docs/CLAUDE_CODE_IMPLEMENTATION.md`，并如实说明样本小。

### 11.8 「这一版完成」的判定
1. 现有 69 项测试照旧（68 项通过、1 项探测跳过）。
2. 11.2、11.3、11.4 全过，两个 Python 版本各一遍。
3. `python3 scripts/build_claude_plugin.py` 自检通过。
4. `PYTHONPATH=dist/claude-plugin/lib python3 -m miaomory_claude doctor` 在本机跑完并给出每一项的结果。它只运行 `claude --version`、`claude --help`、`claude auth status`，不调模型。
5. 探测和评测的代码写好并能被跳过。**跑不跑由你决定。**
6. `git status`（或文件清单比对）显示：除了本文 4.1 列的新文件，没有任何文件被改动。

---

## 12. 实现顺序
每一步结束时测试都要是绿的。
| 步 | 做什么 | 完成标准 |
|---|---|---|
| N0 | 生成冻结清单；建 `hosts/claude/` 骨架和 `paths_claude.py` | 冻结检查通过 |
| N1 | `settings.py`、`logs.py`、`opener.py`、`print_model.py`、假 `claude` | 命令行、环境变量、能力缓存、失败分类、配置共用各组通过 |
| N2 | `parts.py`、`transcript.py`、`prompt_clean.py`、`hooks.py`、`health.py` | 切片、分片协议、恢复、钩子、过滤、健康提示各组通过 |
| N3 | `mcp_server.py`、`spawn.py`、`worker.py`、`cli.py` | MCP、后台进程、模型设置各组通过 |
| N4 | 插件骨架、五个技能、`build_claude_plugin.py`、市场文件 | 打包自检通过 |
| N5 | 冒烟测试 | K1 到 K9 和改写的 S 步骤全过 |
| N6 | 探测 A、B 和评测脚本（只写不跑）；`install.sh`；两份文档 | 11.8 六条成立 |
| N7 | （要你同意）跑探测 A、B，按结果定 5.3 用哪条路、补 7.5 的字样表 | 报告写出每一项 |
| N8 | （要你同意）小批评测阶段一、阶段二 | 结论写进实现说明 |

---

## 13. 风险与待定问题

### 13.1 风险
| # | 风险 | 影响 | 应对 |
|---|---|---|---|
| 1 | **分片注入靠的是文档里的一句话**（每个钩子单独计数），没有别家这么用过 | 行为变了的话，开会话带不全记忆，而且钩子仍显示成功，不容易发现 | 探测 B 先确认；每片有编号；`doctor` 加一项「上一次开会话切了几片、多大」；备选见 5.3.5 |
| 2 | **`--bare` 将来成为 `-p` 的默认**（官方预告） | 到那天，订阅登录可能不能直接用于 `claude -p`，后台整理会停 | 现在不依赖 bare。到时候看官方给不给关掉的开关。退路：`claude setup-token` 生成一年期的订阅令牌，但 bare 模式也不读它，所以只在非 bare 下有用。**这是整个方案最大的外部依赖** |
| 3 | **订阅登录会到期，用得再多也不续** | 到期后后台整理停下，对话照记但不整理。你用桌面版时察觉不到 | 5.3.6 的提醒；`memory_status`；恢复后按原定时间补做，不丢 |
| 4 | **桌面版的登录和命令行版可能不是同一份** | 只装了桌面版、没在终端里登录过的用户，后台调用会报没登录 | `doctor` 检查；安装说明里写「先在终端里 claude auth login 一次」。你的机器要先过 C1 |
| 5 | 后台调用继承了不该继承的环境 | 走到错误的地址、用过期的令牌、推理强度被环境变量盖成 xhigh | 白名单；有单元测试 |
| 6 | 后台调用把用户的插件和 MCP 服务也带起来（比如你的 telegram 机器人） | 抢消息，或者别的副作用 | `--safe-mode`、`--setting-sources ""`、`--strict-mcp-config` 三个一起上；探测 A 看 `system/init` |
| 7 | **谁先拉起谁整理**，换着模型写同一份记忆 | 条目的措辞风格可能不一致；额度扣在哪边不固定 | 代码层的核对不依赖模型；状态如实显示。要固定见 13.2 第 4 条 |
| 8 | Haiku 低档的效果没测过 | 原话核对通过率、JSON 稳定性可能不如 Luna | 11.7 的小批评测；不行就把默认换成 `sonnet` |
| 9 | Claude Code 自带的 auto memory 和 Miaomory 并存，索引文件还同名 | 模型可能把该交给 Miaomory 的事只写进了自带记忆；两套记忆内容不一致 | 宿主补充里写明分工；`doctor` 提示它开着。不替用户关 |
| 10 | 后台消耗你的 Claude 订阅额度 | 可能更早撞到额度上限 | 默认 Haiku 低档；每天 300 次上限（两边合计）；`memory_status` 显示今天调了几次 |
| 11 | 每次开会话注入两三万词元 | 占上下文，计入用量 | 同 Codex 版。`inject.notebook` 可关 |
| 12 | 宿主生成的「用户消息」种类多（任务通知、队友消息、channel） | 被当成用户说的话记下来 | 5.4 的过滤；试用时看日志补表 |
| 13 | Claude Code 更新快 | 参数、钩子字段、报错文字都可能变 | 能力缓存；字段全部按「可能缺失」读；`doctor` 一次查清 |
| 14 | 组织管控的机器 | 可能禁用非托管的钩子，或者 `--strict-mcp-config` 被拒 | 7.6 有降级；整体不保证能用，`doctor` 说明 |
| 15 | 两个适配层有四五百行重复代码 | 一边修了另一边忘了 | 同源检查；以后合并（13.3） |
| 16 | 模型有 Bash 和 Read，能直接读 `~/.miaomory` | 绕过遮密钥 | 同 Codex 版第 7 条：宿主自己的会话记录本来就明文存着同样的原话。宿主补充里说了不要直接读写 |

### 13.2 需要你确认的
每条都有默认做法，不回复就按默认做。
| # | 问题 | 默认做法 | 另一种选择 |
|---|---|---|---|
| 1 | **Claude Code 版和 Codex 版共用 `~/.miaomory` 吗** | 共用。但真装之前先用试用目录跑几天（10.4） | 分开两份。互不干扰，但两边互相不知道对方的事 |
| 2 | **要不要跑真实探测和评测**。前提是本机命令行版 `claude` 登录有效，没登录要你自己运行一次 `claude auth login` | 都不跑，等你说 | 探测 A：1 次 Haiku 调用。探测 B：约 3 次。评测阶段一约 220 次，阶段二约 780 次。探测强烈建议跑，它决定分片这条路走不走得通 |
| 3 | **记忆工具的权限确认** | 不自动批准。你第一次用每个工具时点「以后都允许」，或自己加一条允许规则 | 让安装脚本代加规则（会改 `~/.claude/settings.json`，改前备份）；或用钩子自动批准（不推荐） |
| 4 | **谁先拉起谁整理，可以接受吗** | 接受，这一版只能这样 | 固定用某一边。要先升级你在用的 Codex 版，让它也认这个设置。升级要重装、可能要重新信任钩子 |
| 5 | **Claude Code 自带的 auto memory** | 并存，在说明里写清分工 | 建议你关掉自带的（你自己在设置里关，我们不代改） |
| 6 | **telegram 等 channel 进来的消息记不记** | 先不记，等试用时看清它们长什么样 | 当成你说的话记下来（要能分清发消息的是不是你本人） |
| 7 | **发布的细节**：GitHub 仓库名；许可证（现在是 UNLICENSED）；打包产物进仓库；Codex 的市场名现在叫 `miaomory-local`，公开时要不要改名（改了你本机要重装一次） | 这一版都不动，发布前再定 | — |
| 8 | **默认的备选模型** | Haiku 不可用时换 `sonnet` | 不设备选，直接停下等恢复 |

英文提问时注入「请用英文回答」这个开关，沿用 Codex 版的设置和你当时的决定。

### 13.3 以后可以做的
- 把两个适配层的公共部分抽成一个包；两边的后台进程认同一个「用哪边的模型整理」的设置。
- 探测通过后，按结果把 SessionStart 的登记片数调到刚好够用。
- 被打断的一轮，从会话记录里找回模型已经说出的部分。
- `--json-schema` 输出模式。
- 在 `PreCompact` 时提前把这段对话记账。
- Windows。

---

## 附录 A. 来源

### A.1 官方文档（2026-11-23 抓取，都在 `https://code.claude.com/docs/en/` 下）
| 内容 | 页面 |
|---|---|
| 钩子：事件、输入输出、1 万字上限、并行、后台进程、超时 | `hooks.md` |
| 无界面模式、bare 模式和登录、输出格式 | `headless.md` |
| 命令行参数 | `cli-reference.md` |
| 模型别名、推理强度、优先级 | `model-config.md` |
| 登录、凭证优先级、存放位置、到期 | `authentication.md` |
| 权限规则、MCP 工具的规则写法 | `permissions.md` |
| 错误信息 | `errors.md` |
| 插件清单 | `plugins/manifest-reference.md` |
| 插件的各个部件、工具全名 | `plugins/components.md` |
| 市场文件 | `plugins/marketplace-reference.md` |
| 安装、一条命令安装 | `plugins/install.md` |
| 加载、缓存、版本、`--plugin-dir` | `plugins/loading.md` |
| mod：事件、上限 | `plugins/mods/reference.md`、`plugins/mods/events.md` |

Agent SDK 的 TypeScript 参考页太长，结果消息的完整字段没读到，所以列为待探测（C3）。

### A.2 本机核实用过的命令和文件
- 命令：`claude --version`、`claude --help`，以及 `plugin`、`plugin install`、`plugin marketplace add`、`plugin validate`、`auth`、`auth status`、`mcp`、`doctor` 等子命令的 `--help`。**没有运行过 `claude -p`，没有运行过任何会改配置的命令。**
- 只读的文件：
  - `~/.claude/plugins/marketplaces/claude-plugins-official/` 下官方插件的清单、钩子配置，以及 `plugins/security-guidance/hooks/llm.py`、`plugins/plugin-dev/` 的参考文档；
  - `~/.claude/plugins/installed_plugins.json`、`known_marketplaces.json`；
  - `~/.claude/settings.json`、`~/.claude.json`：只看了键名和少数非敏感值，没有读任何凭证；
  - `~/.claude/projects/*/*.jsonl`：只统计了结构（类型、键名、数量），没有读内容；
  - 本会话的环境变量：只看了变量名；
  - `claude` 二进制：只搜了模型名、参数名、环境变量名这几类字符串。
- 用引擎在临时目录里量了开会话内容各部分的大小。没有碰 `~/.miaomory`，没有在项目里产生文件。

### A.3 别家插件的源码
| 插件 | 位置 |
|---|---|
| Supermemory | `github.com/supermemoryai/claude-supermemory`，提交 `69ddd08` |
| mem0 | `github.com/mem0ai/mem0`，提交 `f93aba4`，`integrations/claude-code-plugin/` |
| claude-mem | `github.com/thedotmack/claude-mem`，提交 `29bc1cd` |

由子代理通过网页读取，没有安装、没有运行。
