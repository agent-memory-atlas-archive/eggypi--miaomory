<p align="center"><img src="docs/assets/miaomory-logo.png" width="128" alt=""></p>

<p align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/assets/miaomory-wordmark-dark.svg"><img src="docs/assets/miaomory-wordmark.svg" height="60" alt="Miaomory"></picture></p>

<p align="center"><b>给 Personal Agent 用的长期记忆</b></p>

<p align="center">记住你说过的话，也记住你没明说的偏好<br>LongMemEval 记忆评测 93.4%，第一梯队，中英文同样出色<br>Codex 和 Claude Code 共用一份本地记忆库，插件免费，后台整理使用你的模型账户</p>

<p align="center">中文 · <a href="README.en.md">English</a></p>

## 换个助手，它还记得吗？

这段 [24 秒中文演示](https://eggypi.github.io/miaomory/#recall-demo)里，Codex 插件记下一句偏好，Claude Code 插件用两个关键词找回了原话。你可以[查看实测代码与输出](examples/cross-host-recall.ipynb)，也可以[在 Colab 换句话重跑](https://colab.research.google.com/github/eggypi/miaomory/blob/main/examples/cross-host-recall.ipynb)，无需安装助手或配置模型密钥。

1. 在同一台电脑上给两个助手[安装 Miaomory](#安装)。在 Codex 里说：「记住，我看代码评审时，喜欢先看会影响用户的问题。」
2. 等后台整理完这一轮，在 Claude Code 里开一个新会话，问：「我喜欢先看哪类评审意见？」
3. 追问「我当时是怎么说的？」核对它找到的原话。只装了一个助手，也可以在这个助手的新会话里试。

记忆文件保存在本机。后台整理时，相关对话片段会发给你配置的模型，使用该模型账户的额度。如果这次帮你省下了重复交代的工夫，欢迎给项目一颗 Star。

试过之后，欢迎[告诉我们有没有找回原句](https://github.com/eggypi/miaomory/issues/new?title=%E8%B7%A8%E5%8A%A9%E6%89%8B%E8%AE%B0%E5%BF%86%E8%AF%95%E7%94%A8%E5%8F%8D%E9%A6%88&body=%E7%B3%BB%E7%BB%9F%E5%92%8C%E5%8A%A9%E6%89%8B%EF%BC%88%E5%9C%A8%E5%93%AA%E9%87%8C%E8%AE%B0%E4%B8%8B%EF%BC%8C%E5%9C%A8%E5%93%AA%E9%87%8C%E6%9F%A5%E6%89%BE%EF%BC%89%EF%BC%9A%0A%0A%E6%83%B3%E6%89%BE%E5%9B%9E%E4%BB%80%E4%B9%88%EF%BC%88%E5%8F%AF%E7%94%A8%E8%99%9A%E6%9E%84%E4%BE%8B%E5%8F%A5%EF%BC%89%EF%BC%9A%0A%0A%E5%AE%9E%E9%99%85%E6%89%BE%E5%9B%9E%E4%BA%86%E4%BB%80%E4%B9%88%EF%BC%8C%E6%88%96%E5%8D%A1%E5%9C%A8%E5%93%AA%E4%B8%80%E6%AD%A5%EF%BC%9A%0A)。公开反馈可以用虚构例句。

## 得分第一梯队，成本约 1/4

LongMemEval 是一场 500 道题的 Agent 记忆考试，每道题背后有十几万字的历史聊天，考 Agent 记不记得准、跟不跟得上你的变化、不知道时会不会老实说。

- **得分**：在这 500 道题上，我们答对了 93.4%，和 Mem0、Mastra、Zep 这些优秀实验室的开闭源项目（90 到 95 分不等）同属第一梯队。
- **成本**：按每百万 Token 的价格对比本项目和 Supermemory 记忆插件的费用，约为它的 1/4。

> 注：各项目的题量、答题模型和算分方法不同，只能近似参考，几分之差更像误差。按题型分别算正确率再取平均，我们是 94.8%。答题的是帮你干活的 Agent；记忆整理员 Agent 分别用 GLM 5.3 Flash（关闭思考）和 GPT-6 Luna（低推理强度）测过，结果没有显著差异。

**详细设计思路与架构参考**：[《AI 不记事，却越来越懂你：第一梯队的个人助理记忆是怎么设计的》](docs/ARTICLE.md)（全文手写）

## 安装

按你的系统，复制对应的提示到 Claude Code 或 Codex。你也可以先[查看安装步骤](INSTALL_FOR_AGENTS.md)。

**Mac**

1. 两个都装：

   ```text
   请帮我在这台 Mac 上安装 Miaomory 长期记忆插件，
   同时装进 Claude Code 和 Codex。
   照 https://github.com/eggypi/miaomory/blob/main/INSTALL_FOR_AGENTS.md
   的步骤做（系统 Mac，目标 both），
   装完按文档最后的检查清单告诉我结果。
   ```

2. 只装 Claude Code：

   ```text
   请帮我在这台 Mac 上安装 Miaomory 长期记忆插件，
   只装进 Claude Code。
   照 https://github.com/eggypi/miaomory/blob/main/INSTALL_FOR_AGENTS.md
   的步骤做（系统 Mac，目标 claude），
   装完按文档最后的检查清单告诉我结果。
   ```

3. 只装 Codex：

   ```text
   请帮我在这台 Mac 上安装 Miaomory 长期记忆插件，
   只装进 Codex。
   照 https://github.com/eggypi/miaomory/blob/main/INSTALL_FOR_AGENTS.md
   的步骤做（系统 Mac，目标 codex），
   装完按文档最后的检查清单告诉我结果。
   ```

**Windows**

1. 两个都装：

   ```text
   请帮我在这台 Windows 电脑上安装 Miaomory 长期记忆插件，
   同时装进 Claude Code 和 Codex。
   照 https://github.com/eggypi/miaomory/blob/main/INSTALL_FOR_AGENTS.md
   的步骤做（系统 Windows，目标 both），
   装完按文档最后的检查清单告诉我结果。
   ```

2. 只装 Claude Code：

   ```text
   请帮我在这台 Windows 电脑上安装 Miaomory 长期记忆插件，
   只装进 Claude Code。
   照 https://github.com/eggypi/miaomory/blob/main/INSTALL_FOR_AGENTS.md
   的步骤做（系统 Windows，目标 claude），
   装完按文档最后的检查清单告诉我结果。
   ```

3. 只装 Codex：

   ```text
   请帮我在这台 Windows 电脑上安装 Miaomory 长期记忆插件，
   只装进 Codex。
   照 https://github.com/eggypi/miaomory/blob/main/INSTALL_FOR_AGENTS.md
   的步骤做（系统 Windows，目标 codex），
   装完按文档最后的检查清单告诉我结果。
   ```

## 许可证

[Apache License 2.0](LICENSE)。
