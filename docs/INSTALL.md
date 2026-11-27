# 在 Codex 里安装、信任、卸载（按官方插件方式）

原生 Windows 的安装步骤和本机验证结果见 [Windows 适配与发布说明](WINDOWS_RELEASE.md)。

> 2026-11-23 插件改名为 Miaomory：先卸掉了旧的 `jishi@jishi-local`，再装上 `miaomory@miaomory-local`。改名后要在 `/hooks` 里**重新信任**三个钩子。
> 旧插件留下三段 `[hooks.state."jishi@jishi-local:…"]` 信任记录，指向的插件已经不在了，不起作用，可以留着，也可以手动删掉。

2026-11-23 已在本机装好（codex-cli 0.162.0）。装之前备份了 `~/.codex/config.toml`，在 `~/Desktop/Codex配置备份_2026-11-23/`。

## 装了什么

安装只给 `~/.codex/config.toml` 加了下面两段，其余一个字没变：

```
[marketplaces.miaomory-local]
source_type = "local"
source = "<源码目录>"

[plugins."miaomory@miaomory-local"]
enabled = true
```

插件文件被 Codex 复制到了 `~/.codex/plugins/cache/miaomory-local/miaomory/0.1.0/`。记忆数据会放在 `~/.miaomory/`，第一次真正用到时才建。

你在 `/hooks` 里信任钩子之后，Codex 又在 `config.toml` 末尾记下了三段 `[hooks.state."miaomory@miaomory-local:…"]`。这是信任记录，内容是钩子定义的指纹。

## 2026-11-23 实测（数据写在试用目录，没有动 `~/.miaomory`）

| 步骤 | 结果 |
|---|---|
| 记忆工具 | Codex 自动加载插件带的记忆服务，`remember`、`memory_search` 都能调，不弹确认框 |
| 三个钩子（信任后） | 开会话、存用户消息、存回复各用 10 到 20 毫秒；一轮的用户消息和回复都存下，轮次正确结束；数据目录的环境变量能传给钩子 |
| 后台进程 | 会话结束后仍在运行。安静满 10 分钟后用 Luna 低档记账：写了当天流水，两条原话核对通过的记忆条目（「喜欢乌龙茶」记为偏好；「下周三带老周吃海南鸡饭」记为事件，有效期自动算到 12 月 2 日），老周进了人物整理的队列 |
| 跨会话 | 新开一个会话，不调任何工具，直接答出「你喜欢喝乌龙茶；老周下周三从上海来新加坡出差」 |
| 不自己触发自己 | 后台整理时调用的 `codex exec` 没有再触发插件的钩子，没有多存任何消息 |

试用用的后台进程已经停掉。试用数据在 `evals/trial/`，可以随时删。

## 什么时候要重新信任钩子

2026-11-23 实测：
- **要重新信任**：钩子本身变了的时候，比如改了钩子的命令、说明，或者插件改了名字；
- **不用重新信任**：只改插件内部代码，重装后钩子照常运行。

## 安装（以后重装或升级时照做）

先打包：

```bash
cd <源码目录> && python3 scripts/build_plugin.py
```

添加本地 marketplace：

```bash
codex plugin marketplace add <源码目录>
```

安装插件：

```bash
codex plugin add miaomory@miaomory-local
```

## 信任三个钩子（需要你自己做）

这是 Codex 的安全审核：插件带的钩子要你亲自看过、点了信任才会运行。插件更新、钩子有改动后，要重新信任一次。

1. 在终端里打开 Codex：

   ```bash
   codex
   ```

2. 输入 `/hooks`，找到 Miaomory 的三个钩子。每个都写了说明（`statusMessage`），脚本名也能看出用途：

   | 钩子 | 脚本 | 说明 |
   |---|---|---|
   | SessionStart | `session_start_load_memory.py` | Miaomory：开会话，带上你的长期记忆 |
   | UserPromptSubmit | `user_prompt_save_and_recall.py` | Miaomory：找出相关记忆，并记下这句话 |
   | Stop | `stop_save_reply.py` | Miaomory：记下这一轮的回复 |
3. 三个都选「信任」。

没信任之前：
- 记忆工具照常能用：查记忆、读文件、记住、忘掉、查出处、改记忆模型；
- 但对话不会被自动存下来，开会话时也不会自动带上记忆。

## 试用后看看效果

查看记忆现在的状态：

```bash
PYTHONPATH=~/.codex/plugins/cache/miaomory-local/miaomory/0.1.0/lib python3 -m miaomory_codex doctor
```

看开会话时会带上哪些内容：

```bash
MIAOMORY_HOME=~/.miaomory PYTHONPATH=<源码目录>/src python3 -m miaomory context
```

## 卸载

先卸载插件：

```bash
codex plugin remove miaomory@miaomory-local
```

再移除 marketplace：

```bash
codex plugin marketplace remove miaomory-local
```

做完这两步，`config.toml` 里那两段会被去掉，插件缓存也会被删掉。那三段 `[hooks.state…]` 信任记录可能会留着：留着没有影响，想清干净也可以手动删掉。

记忆数据 `~/.miaomory/` 不会自动删除。确定不要了，可以自己把它移到废纸篓。

如果卸载后 `config.toml` 和备份有出入，可以对照备份 `~/Desktop/Codex配置备份_2026-11-23/config.toml` 手动改回来。

## 注意

- 钩子信任之后，每段对话在安静 10 分钟后，会由后台用你的 Codex 额度整理一次。默认 gpt-6-luna、推理强度低，一份英文记忆按 API 价折算约 3 美分。每天最多 300 次，可以改。
- 后台进程会一直等到当晚 23:30 做完复盘才退出，这是设计如此，它大部分时间在睡眠。
- 不想记某个目录下的对话，可以在 `~/.miaomory/config.json` 的 `capture.exclude_cwd` 里加上这个路径。
- 暂停整个插件：在 `~/.miaomory/config.json` 里把 `enabled` 设成 `false`。
