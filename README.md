<p align="center"><img src="docs/assets/miaomory-logo.png" width="128" alt=""></p>

<p align="center"><img src="docs/assets/miaomory-wordmark.svg" height="60" alt="Miaomory"></p>

<p align="center"><b>给 Personal Agent 用的长期记忆</b></p>

<p align="center">AI 不记事，装上 Miaomory，你的 Agent 越用越懂你。</p>

Miaomory 让 Agent 像个人助理一样记得你：记住你说过的事，摸清你的偏好和喜好，连你没说出口的，也能从平时的聊天里推想出来，回复更心有灵犀。Claude Code 和 Codex 共享同一份记忆，在哪边说过的，另一边都知道。记忆全部存在你自己的电脑上，成本更低，记忆评测的跑分更高。

## 得分第一梯队，成本约 1/4

LongMemEval 是一场 500 道题的 Agent 记忆考试，每道题背后都是几十段、十几万字的历史聊天。它考 Agent 能不能记住很早以前说过的一个准确数字，能不能推断出你生活状态的变化，记忆里没有的时候会不会老实说不知道。

- **得分**：在这 500 道题上，我们答对了 93.4%，和 Mem0、Supermemory、Mastra 这些优秀实验室的开闭源项目（90 到 95 分不等）同属第一梯队。
- **成本**：按每百万 Token 的价格对比本项目和 Supermemory 记忆插件的费用，约为它的 1/4。

> 注：各项目用的题目数量、答题模型和算分方法都不一样，只能近似参考。比如按各类题分别算正确率再取平均，我们是 94.8%；几分的差距在统计上只能说明大家在同一梯队，更像误差。本项目里，帮你干活的 Agent（答题）和记忆整理员 Agent 是分开的；记忆整理员 Agent 分别用 GLM 5.3 Flash（关闭思考）和 GPT-6 Luna（低推理强度）测过，统计上没有显著差异。

**想了解详细的设计思路，请读全文：[《AI 不记事，却越来越懂你：第一梯队的个人助理记忆是怎么设计的》](docs/ARTICLE.md)**。为什么 AI 其实完全「不记事」，为什么要专门雇一位记忆整理员 Agent，它会记些什么，又怎样在对的时间把对的内容找出来，都在这篇文章里。

## 安装

支持 **Codex（0.1.8）和 Claude Code（0.1.4）**，Mac 和 Windows 都能用。记忆存在 `~/.miaomory`（Windows 为 `%USERPROFILE%\.miaomory`）；后台只有一个整理进程，谁先拉起谁整理，用的是那一边自己账号里的模型（Codex：Luna 低档；Claude Code：Haiku 低档）。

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

## 许可证

[Apache License 2.0](LICENSE)。
