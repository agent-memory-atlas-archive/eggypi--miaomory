<p align="center"><img src="docs/assets/miaomory-logo.png" width="128" alt=""></p>

<p align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/assets/miaomory-wordmark-dark.svg"><img src="docs/assets/miaomory-wordmark.svg" height="60" alt="Miaomory"></picture></p>

<p align="center"><b>Long-term memory for your Personal Agent</b></p>

<p align="center">Remembers what you say, and the preferences you never spell out<br>Top-tier 93.4% on the LongMemEval memory benchmark, equally strong in English and Chinese<br>Codex and Claude Code share one local memory store. The plugin is free and uses your model account to organize memories.</p>

<p align="center"><a href="README.md">中文</a> · English</p>

## Can the other assistant recall it?

[Watch the 24-second demo](https://eggypi.github.io/miaomory/en.html#recall-demo), [read the search and its output](examples/cross-host-recall.ipynb), or [change the sample and run it in Colab](https://colab.research.google.com/github/eggypi/miaomory/blob/main/examples/cross-host-recall.ipynb). The demo calls both plugin adapters directly. No assistant installation or model API key is needed.

1. [Install Miaomory](#install) for both apps on the same computer. In Codex, say “Remember that when I read a code review, I want to see issues that affect users first.”
2. Once the background organizer has processed the turn, open a fresh Claude Code chat and ask “Which review findings do I like to see first?”
3. Ask “What were my exact words?” and check the source it finds. With just one app installed, you can try the same steps in a fresh chat in that app.

The memory files live on your machine. Background organization sends relevant conversation excerpts to your configured model and uses that account’s quota. If this saves you from repeating yourself, consider starring the project.

If you tried it, [tell us whether you found the original message](https://github.com/eggypi/miaomory/issues/new?title=Cross-assistant%20recall%20feedback&body=OS%20and%20assistant%28s%29%20used%20to%20save%20and%20search%3A%0A%0AWhat%20I%20wanted%20to%20retrieve%20%28a%20made-up%20example%20is%20fine%29%3A%0A%0AWhat%20I%20got%20back%2C%20or%20the%20step%20where%20I%20got%20stuck%3A%0A). A made-up example is fine for a public report.

## Top-tier score at about 1/4 the cost

LongMemEval is a 500-question memory exam for agents. Behind every question sit well over 100,000 tokens of past chat, and it tests whether the agent recalls details accurately, keeps up as your life changes, and honestly says "I don't know" when it doesn't.

- **Score**: We answered 93.4% of the 500 questions correctly, in the same top tier as open- and closed-source projects from excellent labs such as Mem0, Mastra and Zep (scores ranging from 90 to 95).
- **Cost**: Comparing price per million tokens, this project costs about 1/4 as much as the Supermemory memory plugin.

> Note: Projects differ in question count, answering model and scoring method, so this is only an approximate comparison, and a gap of a few points is closer to noise. Averaging accuracy by question type, we get 94.8%. The questions are answered by the working agent. We tested the memory curator agent with GLM 5.3 Flash (thinking off) and GPT-6 Luna (low reasoning effort), and the results showed no significant difference.

**Design and architecture in detail**: [*AI Doesn't Remember, Yet Gets to Know You Better: How Top-Tier Personal Assistant Memory Is Designed*](docs/ARTICLE.en.md) (translated from the author's hand-written Chinese original)

## Install

Pick your system, then copy the matching prompt into Claude Code or Codex. [Read the installation steps](INSTALL_FOR_AGENTS.md).

**Mac**

1. Both:

   ```text
   Install the Miaomory long-term memory plugin on this
   Mac for both Claude Code and Codex.
   Follow https://github.com/eggypi/miaomory/blob/main/INSTALL_FOR_AGENTS.md
   (OS: Mac, target: both) and report back using the
   checklist at the end.
   ```

2. Claude Code only:

   ```text
   Install the Miaomory long-term memory plugin on this
   Mac for Claude Code only.
   Follow https://github.com/eggypi/miaomory/blob/main/INSTALL_FOR_AGENTS.md
   (OS: Mac, target: claude) and report back using the
   checklist at the end.
   ```

3. Codex only:

   ```text
   Install the Miaomory long-term memory plugin on this
   Mac for Codex only.
   Follow https://github.com/eggypi/miaomory/blob/main/INSTALL_FOR_AGENTS.md
   (OS: Mac, target: codex) and report back using the
   checklist at the end.
   ```

**Windows**

1. Both:

   ```text
   Install the Miaomory long-term memory plugin on this
   Windows PC for both Claude Code and Codex.
   Follow https://github.com/eggypi/miaomory/blob/main/INSTALL_FOR_AGENTS.md
   (OS: Windows, target: both) and report back using the
   checklist at the end.
   ```

2. Claude Code only:

   ```text
   Install the Miaomory long-term memory plugin on this
   Windows PC for Claude Code only.
   Follow https://github.com/eggypi/miaomory/blob/main/INSTALL_FOR_AGENTS.md
   (OS: Windows, target: claude) and report back using
   the checklist at the end.
   ```

3. Codex only:

   ```text
   Install the Miaomory long-term memory plugin on this
   Windows PC for Codex only.
   Follow https://github.com/eggypi/miaomory/blob/main/INSTALL_FOR_AGENTS.md
   (OS: Windows, target: codex) and report back using the
   checklist at the end.
   ```

## License

[Apache License 2.0](LICENSE).
