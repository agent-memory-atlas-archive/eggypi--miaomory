<p align="center"><img src="docs/assets/miaomory-logo.png" width="160" alt="Miaomory"></p>

# Miaomory · 给常驻 Agent 用的长期记忆

> Personal Agent memory: remembers what you say and the preferences you never spell out — top-tier 93% on the LongMemEval benchmark, equally strong in English and Chinese, one memory shared by Codex and Claude Code, no extra bill, private on your machine.
>
> 一份记忆，两个助手。在 Codex 里说过的，Claude Code 已经知道，反过来也一样。哪边在用，哪边就顺手整理，全都留在你自己的电脑上。

（喜欢猫的人起的名字：Miao + Memory。2026-11-23 由 jishi 改名而来。）

## 得分第一梯队，成本约 1/4

LongMemEval 是一场 500 道题的 Agent 记忆考试，每道题背后都是几十段、十几万字的历史聊天。它考 Agent 能不能记住很早以前说过的一个准确数字，能不能推断出你生活状态的变化，记忆里没有的时候会不会老实说不知道。

- **得分**：在这 500 道题上，我们答对了 93.4%，和 Mem0、Supermemory、Mastra 这些优秀实验室的开闭源项目（90 到 95 分不等）同属第一梯队。我之前开发的 Agent 英文只有 61 分，新架构的进步还是很大的。
- **成本**：按每百万 Token 的价格对比本项目和 Supermemory 记忆插件的费用，约为它的 1/4。

> 注：各项目用的题目数量、答题模型和算分方法都不一样，只能近似参考。比如按各类题分别算正确率再取平均，我们是 94.8%；几分的差距在统计上只能说明大家在同一梯队，更像误差。本项目里，帮你干活的 Agent（答题）和记忆整理员 Agent 是分开的；记忆整理员 Agent 分别用 GLM 5.3 Flash（关闭思考）和 GPT-6 Luna（低推理强度）测过，统计上没有显著差异。

**想了解详细的设计思路，请读全文：[《AI 不记事，却越来越懂你：第一梯队的个人助理记忆是怎么设计的》](docs/ARTICLE.md)**。为什么 AI 其实完全「不记事」，为什么要专门雇一位记忆整理员 Agent，它会记些什么，又怎样在对的时间把对的内容找出来，都在这篇文章里。

## 安装

支持 **Codex（0.1.8）和 Claude Code（0.1.4）**，Mac 和 Windows 都能用。两边共用同一份记忆 `~/.miaomory`（Windows 为 `%USERPROFILE%\.miaomory`），在哪边说过的事，另一边都知道；后台只有一个整理进程，谁先拉起谁整理，用的是那一边自己账号里的模型（Codex：Luna 低档；Claude Code：Haiku 低档）。

把对应的一句话复制给你的 Agent（Claude Code 或 Codex 都行），它会照 [INSTALL_FOR_AGENTS.md](INSTALL_FOR_AGENTS.md) 装好并逐项检查。如果你的 Claude Code 接的是自己的模型网关或开源模型，它会先问你后台整理用哪个模型（建议 Flash 类，例如 GLM-5.3-Flash、DeepSeek-V4.1-Flash）。

**Mac**

1. 两个都装：
   > 请帮我在这台 Mac 上安装 Miaomory 长期记忆插件，同时装进 Claude Code 和 Codex。照 https://github.com/eggypi/miaomory/blob/main/INSTALL_FOR_AGENTS.md 的步骤做（系统 Mac，目标 both），装完按文档最后的检查清单告诉我结果。
2. 只装 Claude Code：
   > 请帮我在这台 Mac 上安装 Miaomory 长期记忆插件，只装进 Claude Code。照 https://github.com/eggypi/miaomory/blob/main/INSTALL_FOR_AGENTS.md 的步骤做（系统 Mac，目标 claude），装完按文档最后的检查清单告诉我结果。
3. 只装 Codex：
   > 请帮我在这台 Mac 上安装 Miaomory 长期记忆插件，只装进 Codex。照 https://github.com/eggypi/miaomory/blob/main/INSTALL_FOR_AGENTS.md 的步骤做（系统 Mac，目标 codex），装完按文档最后的检查清单告诉我结果。

**Windows**

1. 两个都装：
   > 请帮我在这台 Windows 电脑上安装 Miaomory 长期记忆插件，同时装进 Claude Code 和 Codex。照 https://github.com/eggypi/miaomory/blob/main/INSTALL_FOR_AGENTS.md 的步骤做（系统 Windows，目标 both），装完按文档最后的检查清单告诉我结果。
2. 只装 Claude Code：
   > 请帮我在这台 Windows 电脑上安装 Miaomory 长期记忆插件，只装进 Claude Code。照 https://github.com/eggypi/miaomory/blob/main/INSTALL_FOR_AGENTS.md 的步骤做（系统 Windows，目标 claude），装完按文档最后的检查清单告诉我结果。
3. 只装 Codex：
   > 请帮我在这台 Windows 电脑上安装 Miaomory 长期记忆插件，只装进 Codex。照 https://github.com/eggypi/miaomory/blob/main/INSTALL_FOR_AGENTS.md 的步骤做（系统 Windows，目标 codex），装完按文档最后的检查清单告诉我结果。

<details><summary>English</summary>

- Mac, both: *Install the Miaomory long-term memory plugin on this Mac for both Claude Code and Codex. Follow https://github.com/eggypi/miaomory/blob/main/INSTALL_FOR_AGENTS.md (OS: Mac, target: both) and report back using the checklist at the end.*
- Mac, Claude Code only: same, with *for Claude Code only* and *target: claude*.
- Mac, Codex only: same, with *for Codex only* and *target: codex*.
- Windows: the same three sentences with *on this Windows PC* and *OS: Windows*.

</details>

自己装：Mac 在源码目录运行 `./install.sh both`（或 `claude`、`codex`）；Windows 运行 `.\install.ps1 -Target both`。走自己的模型网关时加 `--claude-model <模型名>`（Windows `-ClaudeModel <模型名>`）。

## 它做什么

- **记**：每轮对话由 Codex 的钩子原样存进本机数据库，不调模型、不联网。
- **整理**：后台进程在设计规定的时间点调**你自己 Codex 账号里的模型**（`codex exec`，不要 API key）整理记忆。
  - 一段对话安静 10 分钟后记账：写流水、记忆条目、长期索引卡。
  - 有人物、项目排队时，整点做关系整理。
  - 每晚 23:30 做复盘。
  - 电脑合上了也不要紧：下次打开时按原定时间补做。
- **用**：
  - 开会话时注入常驻文件和用户原话记事本（上限 2 万词元）。
  - 每条消息前注入时间、时间换算和自动检索到的相关记忆。
  - 另有六个工具：`memory_search`、`memory_get`、`remember`、`forget`、`memory_explain`，以及改记忆模型设置的 `memory_settings`。
- **自己看、自己管**：在 Codex 里说「打开我的记忆文件夹」，会在访达里打开记忆的根目录，所有记忆都是 Markdown 文件。也可以用命令 `python3 -m miaomory_codex open`。插件卡片上放了三句英文提示语，点一下就能用：Set what you call me and your name、Open my memory folder、How do you see me? What kind of person am I to you?
- **第一次见面问称呼**：还不知道怎么称呼你、或你想叫它什么时，第一条回复的开头就会问一句，然后接着回答你的问题；记下后一直这么称呼。24 小时内最多问一次。
- **中文**：切词、虚字、去重、相对时间（大前天、上礼拜……）、中文口语里的密码和卡号、按词元折算的上限，全部保留。

数据只在本机 `~/.miaomory/`。唯一离开本机的，是后台整理时经 `codex exec` 发给你自己账号下模型的材料。

## 记忆用的模型

默认 `gpt-6-luna`，推理强度 `low`。这是本机 Codex 模型表里「快、便宜」的一档。本机没有叫 GPT-5 mini 的模型，luna 就是相当于 mini 的那一档。

2026-11-23 用真实的 `codex exec` 做了小规模实测：后台改用 Luna 低档整理，中文 48 道题对 47 道、英文 12 道全对，和之前用 GLM 整理的成绩一样。原话核对被拒的比例反而更低（2.3%）。一份英文记忆按 API 价折算约 $0.03。详见 `docs/IMPLEMENTATION.md` 3.5 节。

| 模型 | 定位 |
|---|---|
| `gpt-6-luna` | 快、便宜（默认） |
| `gpt-6.2-sol` | 日常主力，更稳，用量更高 |
| `gpt-6.1-terra` | 高效档 |
| `gpt-6.2-astra` | 最强，但不建议：贵，评测表明整理用便宜模型不掉分 |

**在 Codex 对话里直接说就行**，比如「把记忆模型换成 sol」「记忆整理的推理强度调到中」「现在记忆用的什么模型」。Codex 会调 `memory_settings` 工具改配置，下一次后台整理就生效，不用重启。
- 推理强度可选低、中、高；
- 模型只能选上表四个，或者本机 Codex 模型表里看得到的；
- 不在可选范围里的会被拒绝，什么都不改。

也可以用命令。看本机有哪些模型：

```bash
python3 -m miaomory_codex models
```

换模型：

```bash
python3 -m miaomory_codex config model.name gpt-6.2-sol
```

改推理强度：

```bash
python3 -m miaomory_codex config model.reasoning_effort medium
```

后台调用每次都显式传模型和推理强度，不会跟着你平时在 Codex 里用的默认模型走。每天最多 300 次（`model.max_calls_per_day`）。

## 目录

```
docs/DESIGN.md          完整设计方案（Fable 5.2 写）
docs/IMPLEMENTATION.md  实现说明：和方案的出入、测试结果
src/miaomory/              记忆引擎（只用 Python 标准库，3.9+，不认识 Codex）
  core/                 评测代码原样搬来（只改了导入写法）
  host_memory.py        放到「不常驻」宿主上要覆盖的几处：按会话分段、两类失败、关系整理分批……
  engine.py             MemoryEngine：宿主唯一要用的类
hosts/codex/miaomory_codex/  Codex 适配层：钩子、MCP 服务、后台进程、codex exec 模型
hosts/codex/plugin/       插件骨架（清单、钩子登记、MCP 登记、两个薄入口）
scripts/build_plugin.py   打包成自包含的插件目录 dist/codex-plugin/
tests/                    参考副本、单元、对照、冒烟、探测
```

## 跑测试

```bash
python3 -m unittest discover -s tests -t . -p "test_*.py"
```

```bash
/usr/bin/python3 -m unittest discover -s tests -t . -p "test_*.py"
```

全部测试不联网、不调真实 codex、不花额度，也不碰 `~/.miaomory` 和 `~/.codex`。探测测试会真调一次 `codex exec`，默认跳过：

```bash
MIAOMORY_RUN_PROBE=1 python3 -m unittest tests.probe.test_probe
```

## 发布

```bash
python3 scripts/make_release.py
```

生成 `dist/release/` 下的 `miaomory-src.zip`、`install.sh`、`SHA256SUMS`，附到 GitHub Release。两个客户端都在用户机器上从源码现打包（钩子命令里要写那台机器的解释器路径），所以发布物只有源码包一种，不分平台。

## 以后接 Personal Agent

引擎不依赖 Codex。Personal Agent 要接入，只需要做四件事：
1. 实现一个有 `complete(system, user, *, task) -> str` 的对象，当作后台模型。
2. 每条消息调 `MemoryEngine.record`，开对话时用 `session_context`，每条消息前用 `runtime_context`。
3. 起一个常驻循环，定时调 `advance(now)`。
4. 配置里把 `notebook_refresh` 设成 `nightly`。

## 许可证

[Apache License 2.0](LICENSE)。
