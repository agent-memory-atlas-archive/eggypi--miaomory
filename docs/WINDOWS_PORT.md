# Miaomory · Windows 移植说明

本文记录移植前的设计和排查计划。当前版本、实测结果及发布步骤见 [Windows 适配与发布说明](WINDOWS_RELEASE.md)。

> 2026-11-24 · 在 Mac 上写，给在 Windows 上接手开发的人和 Agent 看。
> 目标：让 Codex 插件和 Claude Code 插件在 Windows 上也能用，Mac 上的行为一点不变。

## 0. 先看结论

- 记忆本身（`src/miaomory/` 里的记账、复盘、检索、遗忘）**不用改**，它只用了标准库、SQLite 和普通文件读写。
- 要改的是外面那层接宿主的代码：`hosts/codex/miaomory_codex/` 和 `hosts/claude/miaomory_claude/`，以及两个打包脚本里生成的启动命令。
- 一共有 **5 处不改就完全不能用**，**9 处能跑但行为不对**，另有 **10 件事只能在 Windows 上实测才知道**。下面第 4 节逐处列了位置、改法和验法。
- 已经准备好一个跨平台小工具的草稿 `docs/windows/oscompat_draft.py`：文件锁、查进程是否还活着、分离启动、结束进程树、钩子自限时间、打开文件夹、UTF-8、环境变量白名单，全在里面。它的 Mac 那一半已经跑通，Windows 那一半要先在 Windows 上自测。
- **建议的做法**：先在 Windows 上判断两个宿主是「原生 Windows」还是「跑在 WSL 里」（第 2 节），再按第 5 节的顺序一步步改，每一步都跑测试。

## 1. 现在的状态（Mac）

| 项 | 状态 |
|---|---|
| Codex 插件 | 0.1.6，已在 Mac 上真实使用。后台用 `codex exec`，记忆模型默认家族名 `luna`（自动用最新的 Luna） |
| Claude Code 插件 | 0.1.2，已装在 Mac 的 Claude Code 里，终端和桌面版 Code 页都在用。后台用 `claude -p`，默认 `haiku` + `low` |
| 测试 | 124 项，Mac 上 Python 3.14 和 3.9 都全过（3 项是要真调模型的探测，默认跳过） |
| Windows | **没有支持**。直接装上会静默不工作：钩子一加载就因为 `fcntl` 报错，然后按规矩以退出码 0 退出，什么都不记 |

两个插件共用一份记忆 `~/.miaomory`（Windows 上就是 `%USERPROFILE%\.miaomory`），后台全机只有一个整理进程，靠一把文件锁保证。

## 2. 第一步：先弄清两个宿主在 Windows 上怎么跑

| 情况 | 意味着什么 | 怎么办 |
|---|---|---|
| 宿主跑在 **WSL** 里（Linux 环境） | 现在的代码基本是 Linux 能跑的，只有「打开文件夹」要改成 `explorer.exe` 或 `wslview` | 先在 WSL 里直接跑测试，改动最少 |
| 宿主是 **原生 Windows** 程序 | 要做本文第 4 节的全部改动 | 照第 5 节的顺序改 |
| **一个在 WSL、一个原生** | 两边的 `~` 不是同一个地方，文件锁也互相不认得，会出现两个后台进程同时写一份记忆 | **不要共用一份记忆**：两边各用各的 `MIAOMORY_HOME`，或者统一成同一种环境 |

怎么判断：在宿主里让它执行 `python -c "import os,sys;print(os.name, sys.platform)"`，`nt win32` 是原生 Windows，`posix linux` 是 WSL。

## 3. 不能变的规矩（沿用 Mac 版）

1. 不改记忆的设计。`src/miaomory/` 只做跨平台必须的改动，比如新加 `oscompat.py`。
2. 钩子永远退出码 0，标准输出要么为空，要么只有一行合法 JSON；钩子里不调模型、不联网。
3. 后台整理全机只有一个进程，Codex 版和 Claude Code 版**用同一把锁** `run/worker.lock`，在同一台机器上必须用同一种加锁方式。
4. 后台调用 `codex exec` / `claude -p` 时只传白名单里的环境变量，并带 `MIAOMORY_INTERNAL=1`、专用工作目录 `run/exec-cwd`，防止插件自己的钩子再被触发。
5. 不调模型的测试不联网；任何测试都用临时的 `MIAOMORY_HOME`，不碰真实的 `~/.miaomory`。
6. 不替用户绕过宿主的信任和权限机制（比如 Codex 的 `/hooks` 信任，要用户自己点）。
7. **Mac 上的行为不能变**：每一处改动都要求 Mac 上原来的测试照样全过。

## 4. 要改的地方：位置、改法、验法

行号是 2026-11-24 这份代码的；改着改着会变，以函数名为准。「草稿」指 `docs/windows/oscompat_draft.py` 里的函数。

### 4.1 不改就完全不能用

| # | 问题 | 位置 | 改法 | 改完怎么验 |
|---|---|---|---|---|
| A1 | **文件锁用的是 `fcntl`**，Windows 没有这个模块，钩子、后台进程、分片注入一 import 就失败 | Codex：`spawn.py` 第 2、26–27 行（`worker_running`）；`worker.py` 第 2、16–18、93 行（`acquire` 和收尾）。Claude Code：`spawn.py` 第 5、29–30 行；`worker.py` 第 5、19–21、133 行；`parts.py` 第 7、152–156、220 行（`_lock` 和 `serve` 收尾） | 把草稿放到 `src/miaomory/oscompat.py`。`worker_running` 换成 `lock_held(path)`；`acquire` 换成 `try_lock(fd)`；收尾换成 `unlock(fd)`；`parts._lock` 换成 `lock_wait(fd, wait)`。Windows 用 `msvcrt.locking` 锁第 0 个字节，进程退出时系统自动放锁 | 草稿自测；`test_codex_adapter` 的单例测试、`test_claude_adapter.Worker`、`test_claude_parts` 的 12 进程测试、冒烟 S18（两个后台进程只有一个干活）、K5（锁被占时不拉起） |
| A2 | **`os.kill(pid, 0)` 在 Windows 上会直接结束那个进程**（它不是「探一下」，而是真的结束）。Claude Code 版用它判断后台进程和上一片钩子还在不在，会把它们杀掉 | Claude Code：`settings.py` 第 188 行（`pid_alive`，`who_is_working` 在用）；`parts.py` 第 265 行（`wait_turn` 等上一片退出） | 换成草稿的 `pid_alive(pid)`：Windows 上用 `OpenProcess` + `GetExitCodeProcess`（返回 259 表示还在跑），只查不动 | 单元测试 `Worker.test_lock_held_by_other_side`、`test_worker_info_written_and_removed`；`test_claude_parts.Processes.test_exit_in_part_order` |
| A3 | **标准输入输出的编码**。中文 Windows 默认是 GBK：钩子读宿主给的 JSON 会把中文读乱；往外写含中文的 JSON 会报错或乱码 | 两个版本的 `hooks.py`（`main` 里读 `sys.stdin`、`_emit` / `_out` 写 `sys.stdout`）和 `mcp_server.py`（`main` 的读写） | 两件都做：① 打包脚本生成的启动命令加 `-X utf8`（见 A5）；② `hooks.main` 和 `mcp_server.main` 第一行调用草稿的 `utf8_stdio()` | 冒烟测试里的中文轮次；在 Windows 上手动跑一次钩子：`echo {"session_id":"s","prompt":"你好"} \| python -X utf8 hooks\user_prompt_save_and_recall.py`，看数据库里存的是不是「你好」 |
| A4 | **后台调用的环境变量白名单只有 POSIX 的**（`HOME`、`PATH`……）。Windows 上缺了 `SYSTEMROOT`、`USERPROFILE`、`APPDATA` 这些，`codex` / `claude` / `node` 会启动失败或找不到登录 | Codex：`exec_model.py` 的 `ENV_KEEP` 和 `child_env()`；Claude Code：`print_model.py` 的 `ENV_KEEP` 和 `child_env()` | 白名单加上草稿的 `platform_env_keep()`（Windows 上返回 `WIN_ENV_KEEP`，Mac 上是空集，所以 Mac 不变）。注意 Windows 的变量名不分大小写 | `test_claude_adapter.CommandLine.test_env_whitelist` 加一组 Windows 断言；探测 A 在 Windows 上能真调通 |
| A5 | **启动命令写的是 `python3`**。Windows 上 `python3` 常常是指向应用商店的占位程序，一调就卡住或弹商店 | Codex：`hosts/codex/plugin/hooks/hooks.json` 三条、`hosts/codex/plugin/.mcp.json`；Claude Code：`scripts/build_claude_plugin.py` 第 32 行（`hooks_json` 里的 `cmd()`）、`hosts/claude/plugin/.mcp.json` | 两个打包脚本加一个参数 `--python <命令>`：Mac 默认 `python3`，Windows 默认 `py -3 -X utf8`（没有 `py` 启动器就用 `python -X utf8`，或者安装脚本探测到的 `python.exe` 完整路径）。Codex 的 hooks.json 改成由打包脚本生成，和 Claude Code 版一样 | 打包自检加一条：命令里的解释器在本机真的能跑起来（`<命令> -c "import sys"` 退出码 0） |

### 4.2 能跑但行为不对

| # | 问题 | 位置 | 改法 | 验法 |
|---|---|---|---|---|
| B1 | 钩子自限时间用 `SIGALRM`，Windows 没有，被 `try` 吞掉后钩子就没有时间上限了 | 两个 `hooks.py` 的 `main`（Codex 第 159–160 行，Claude Code 第 250–251 行） | 换成草稿的 `exit_after(秒数)`：Windows 上起一个守护线程，到点 `os._exit(0)` | 草稿自测里的「按时退出」 |
| B2 | 拉起后台进程用 `start_new_session=True`，Windows 上无效：钩子一退出，后台进程可能跟着被宿主结束，或者弹出一个黑窗口 | 两个 `spawn.py` 的 `ensure_worker` | 换成草稿的 `spawn_detached(args, env=, cwd=, out=)`：Windows 上用 `DETACHED_PROCESS \| CREATE_NEW_PROCESS_GROUP`，先试 `CREATE_BREAKAWAY_FROM_JOB`（宿主可能把钩子放在「关掉就全杀」的作业对象里），不允许就退回 | 真机：关掉宿主会话后，任务管理器里后台的 python 还在，`logs/worker.log` 里有到点的记账 |
| B3 | 后台调用超时用 `os.killpg` 结束进程组，Windows 没有 | Codex：`exec_model.py` 第 196–204 行；Claude Code：`print_model.py` 第 275–283 行 | 启动时用草稿的 `child_group_kwargs()`，超时用 `kill_tree(p)`（Windows 上是 `taskkill /T /F`） | 假 codex / 假 claude 的 `slow` 模式，配置里把 `call_timeout_sec` 调小 |
| B4 | 打开记忆文件夹用的是 `open`（访达）或 `xdg-open` | 两个 `opener.py` | 换成草稿的 `open_folder(path, override_cmd)`：Windows 上用 `os.startfile`，WSL 里用 `explorer.exe`。**两个 `opener.py` 要改得一模一样**（有一项测试要求两份去掉包名后逐字节相同） | `test_open_folder`；真机点一下 `/miaomory:open` |
| B5 | 判断「工作目录是不是后台专用目录」的 `under()`，Windows 上不分大小写、盘符写法也会不同，可能漏判，导致后台调用里的钩子把内部消息记下来 | 两个 `settings.py` 的 `under()` | 换成草稿的 `under()`（加了 `normcase`） | 冒烟 S7、K7（后台调用里触发的钩子必须自己退出） |
| B6 | 原子写文件用 `os.replace`，Windows 上目标文件正被别的进程打开时会报 `PermissionError`。12 个分片钩子同时读写，最容易撞上 | Claude Code：`parts.py` 的 `_atomic`、`settings.set_keys`、`health._write`、`print_model` 的能力缓存；Codex：`settings.save`；引擎 `engine._write_notebook_cache` | 换成草稿的 `replace_retry()`（等 50 毫秒重试，最多 40 次）。引擎那一处属于跨平台必须的改动，可以改 | `test_claude_parts` 的 12 进程测试在 Windows 上连跑 10 次不出错 |
| B7 | 找 `codex` / `claude` 可执行文件只认 Mac 的常见位置。另外 npm 装的 `codex.cmd`、`claude.cmd` 是批处理包装：**带换行、引号的参数经过 `.cmd` 会被破坏**。Codex 版把整段系统提示词放在 `-c developer_instructions=…` 里传，Windows 上走 `.cmd` 一定出错 | Codex：`settings.codex_bin()`；Claude Code：`settings.claude_bin()`（`KNOWN_BINS`） | 加上 Windows 的常见位置：`%USERPROFILE%\.local\bin\claude.exe`、`%APPDATA%\npm\`、`%LOCALAPPDATA%\Programs\`、桌面版自带的 `CLAUDE_CODE_EXECPATH`。**优先找原生 `.exe`**；只找到 `.cmd` 时，Codex 版改用不经过命令行的方式传系统提示词（配置里已有 `system_channel`，可以加一个「写进临时文件」的通道），Claude Code 版本来就用 `--system-prompt-file`，没问题 | `doctor` 在 Windows 上能找到可执行文件；探测 A |
| B8 | 时区名：引擎从 `/etc/localtime` 取时区名，Windows 上没有这个文件，会退回 Windows 自己的时区显示名（可能是本地语言的「中国标准时间」）。配置里写 `Asia/Singapore` 这种 IANA 名时，Windows 的 Python 没有时区数据库 | 引擎 `engine.py` 的 `system_tz()`、`MemoryEngine.__init__` | 代码已经兜底（取不到就用系统本地时间），不会出错。建议：`pip install tzdata` 后在配置里写 IANA 名；或者在 `system_tz()` 里加一张 Windows 时区名到 IANA 名的小对照表 | 看 `USER.md` 的 Timezone 一行和运行时上下文里的时区 |
| B9 | 文件权限 `chmod 0o600 / 0o700` 在 Windows 上基本无效 | 引擎 `store.py` 第 91 行、`engine.py` 第 79 行；两个 `settings.py` | 已经用 `try` 包住了，不会出错。Windows 上记忆目录在 `%USERPROFILE%` 下，靠用户目录本身的权限保护。说明里写清楚即可 | — |

### 4.3 只能在 Windows 上实测才知道的

| # | 要确认什么 | 为什么要紧 |
|---|---|---|
| C1 | 两个宿主在 Windows 上用什么程序执行钩子命令：Git Bash、cmd 还是 PowerShell？`${PLUGIN_ROOT}` / `${CLAUDE_PLUGIN_ROOT}` 是宿主自己替换的还是交给 shell？路径里的反斜杠和空格会不会出问题 | 决定 A5 的命令怎么写。建议先把项目放在**没有空格、没有中文的路径**下 |
| C2 | Codex 在 Windows 上支不支持插件钩子、怎么信任（`/hooks`） | Codex 版的三个钩子能不能跑 |
| C3 | 钩子进程和 MCP 服务能不能拿到 `MIAOMORY_HOME` 等环境变量 | 试用目录（`--trial-home`）靠它 |
| C4 | Claude Code 在 Windows 上把订阅登录存在哪（`%USERPROFILE%\.claude\.credentials.json` 还是系统凭据管理器）；后台分离进程里调 `claude -p` 能不能读到 | 后台整理能不能用你的订阅；读不到就是「没登录」，插件会在开会话时提醒 |
| C5 | Codex 的登录存在哪（一般是 `%USERPROFILE%\.codex\auth.json`），`codex exec` 在后台进程里能不能用 | 同上 |
| C6 | Claude 桌面版在 Windows 上自带的 claude 在哪（看 `CLAUDE_CODE_EXECPATH`），它的 12 片注入到达顺序是否正确 | Mac 上桌面版 2.1.330 曾经顺序乱过，已经用「按片号顺序退出」修好；Windows 要用探测 B 再确认一次 |
| C7 | 杀毒软件（Defender）扫描会不会让每次起 Python 变慢，12 个分片钩子同时启动会不会超过 15 秒的超时 | 超时的那一片会丢。必要时减少片数（`--parts`）或调大超时 |
| C8 | 插件缓存目录加上 `lib/miaomory/core/...` 会不会超过 Windows 260 字符的路径上限 | 超了文件读不到 |
| C9 | Windows 上桌面版 Claude 的 Code 页是否和终端版共用 `%USERPROFILE%\.claude` 的插件 | 决定只装一次还是要装两次 |
| C10 | `claude plugin install`、`codex plugin add` 在 Windows 上的输出和退出码 | 安装脚本 `install.ps1` 要用 |

## 5. 建议的动手顺序

每一步结束都在 Windows 上跑一遍测试；整个改完再回 Mac 跑一遍，确认 Mac 不受影响。

1. **建一个基线**：解压后先 `git init`，把原样提交一次，之后每一步一个提交，方便回看和带回 Mac。
2. **先跑一遍现有测试，看哪里失败**（第 6 节的命令）。预期是一大片因为 `fcntl` 导入失败的错误，这正常。
3. **加 `src/miaomory/oscompat.py`**：把草稿复制过去，在 Windows 上跑它的自测：`python docs\windows\oscompat_draft.py`。
4. **换掉 A1、A2、B1、B2、B3、B4、B5、B6 的调用**。两个适配层一起改，改法保持一致。
5. **处理编码 A3 和环境变量 A4**。
6. **打包脚本加 `--python`（A5）**，Codex 的 hooks.json 改成由打包脚本生成。
7. **找可执行文件 B7**，并按 C1–C10 实测，把结论写进本文第 4.3 节。
8. **让测试本身能在 Windows 上跑**（第 6 节）。
9. **真机试用**：先用试用目录打包（`--trial-home`），在 Codex 和 Claude Code 里各聊几轮，看 `logs/` 和数据库；再跑探测 A、B。
10. **写 `install.ps1`**，功能照 `install.sh`：`claude`、`codex`、`both` 三选一，`-DryRun`、`-Uninstall`、`-From`。
11. **收尾**：升版本号（Codex 版 0.1.7，Claude Code 版 0.1.3），更新两份实现说明和安装说明，重新生成冻结清单（第 6 节），回 Mac 跑全部测试并重装 Mac 上的两个插件。

## 6. 测试

### 6.1 怎么跑
```bat
cd C:\dev\miaomory
py -3 -m unittest discover -s tests -t . -p "test_*.py"
```
Mac 上原来是 Python 3.14 和 3.9 各跑一遍。Windows 上建议装一个新版本（3.12 以上），有条件再装一个 3.9 跑一遍（引擎要求兼容 3.9）。

### 6.2 测试本身要改的地方
| 问题 | 在哪 | 改法 |
|---|---|---|
| 假 `codex` / 假 `claude` 是带 `#!/usr/bin/env python3` 的脚本，Windows 不能直接当可执行文件跑 | `tests/smoke/fake_codex`、`tests/smoke/fake_claude`；测试里用 `MIAOMORY_CODEX_BIN` / `MIAOMORY_CLAUDE_BIN` 指向它们 | 两种办法选一：① 适配层支持「可执行文件是 `.py` 或 Python 脚本时，用 `sys.executable` 去跑它」（只在找可执行文件的地方加几行）；② 测试里生成一个 `.cmd` 包装。推荐 ①，因为 `.cmd` 会破坏带换行的参数（见 B7） |
| 测试里用 `fcntl` 起一个「占着锁的进程」 | `test_claude_adapter.Worker.test_lock_held_by_other_side`、冒烟 K5 | 改用 `oscompat.try_lock` |
| 工作目录写死 `/tmp` | 好几个测试的 `cwd="/tmp"` 和钩子输入里的 `"cwd": "/tmp"` | 换成 `tempfile.gettempdir()` |
| 只读目录测试用 `os.chmod(ro, 0o500)`，Windows 上无效 | 冒烟 S19 | Windows 上跳过这一小步 |
| 冻结检查：`src/miaomory/` 和 `hosts/codex/` 的每个文件都和一份记录好的哈希比对 | `tests/unit/test_claude_frozen.py`、`tests/support/claude_frozen_manifest.json` | 这项检查是为了证明「做 Claude Code 版时没动引擎和 Codex 版」。Windows 移植**会**有意改它们，改完后重新生成清单（下面的命令），并在实现说明里写一句为什么改 |

重新生成冻结清单（在项目根目录）：
```bat
py -3 -c "import hashlib,json,os;o={};[o.__setitem__(os.path.join(dp,f).replace(os.sep,'/'),hashlib.sha256(open(os.path.join(dp,f),'rb').read()).hexdigest()) for b in ('src/miaomory','hosts/codex') for dp,dn,fs in os.walk(b) if '__pycache__' not in dp for f in fs if not f.endswith('.pyc') and f!='.DS_Store'];json.dump(dict(sorted(o.items())),open('tests/support/claude_frozen_manifest.json','w'),indent=1)"
```
注意：清单里的路径要统一用正斜杠，否则 Mac 和 Windows 上算出来对不上；`test_claude_frozen.py` 里比对时也要把 `os.sep` 换成 `/`。

### 6.3 真调模型的探测（要用你的额度，默认跳过）
```bat
set MIAOMORY_RUN_PROBE=1 && py -3 -m unittest tests.probe.test_probe
set MIAOMORY_RUN_CLAUDE_PROBE=1 && py -3 -m unittest tests.probe.test_probe_claude
set MIAOMORY_RUN_CLAUDE_E2E=1 && py -3 -m unittest tests.probe.test_probe_claude_e2e
```
第一个是 Codex 的，后两个是 Claude Code 的。结果写进 `tests/probe/REPORT.md`、`REPORT_CLAUDE.md`。探测 B 不安装插件，只用 `--plugin-dir` 在一个会话里加载。

## 7. 打包、试用、安装（Windows）

```bat
py -3 scripts\build_plugin.py
py -3 scripts\build_claude_plugin.py --trial-home C:\dev\miaomory\evals\trial-win
claude --plugin-dir C:\dev\miaomory\dist\claude-plugin
```
- 试用版的数据写在 `--trial-home` 指定的目录，不碰正式的记忆。
- 正式安装照 `docs/INSTALL.md`（Codex）和 `docs/INSTALL_CLAUDE_CODE.md`（Claude Code），命令一样，路径换成 Windows 的。
- **Windows 上的记忆和 Mac 上的是两份**，不会自动同步。这个压缩包里也没有带 Mac 上的真实记忆。

## 8. 完成的标准

1. Windows 上：全部测试通过（Python 3.12 以上；能装 3.9 的话也跑一遍），`oscompat` 自测通过。
2. Windows 上：探测 A、B 和 Codex 探测都跑通；两个宿主里真实聊几轮，记账、关系整理、每晚复盘都按时发生；关掉宿主后后台进程照样把活做完。
3. Mac 上：同一份代码全部测试照样通过，两个插件重装后照常工作，记忆不受影响。
4. 文档：本文第 4.3 节写上实测结论；两份实现说明加上 Windows 一节；安装说明写上 Windows 的步骤；`install.ps1` 能用。

## 9. 交给 Windows 上的 Agent 的开场说明（可以直接复制）

> 这是 Miaomory 记忆插件项目（Codex 插件 + Claude Code 插件），目前只在 macOS 上能用。请把它移植到 Windows，Mac 上的行为不能变。
> 先读 `START_HERE.md` 和 `docs/WINDOWS_PORT.md`，再按 `docs/WINDOWS_PORT.md` 第 5 节的顺序一步步做。每一步做完都跑测试，告诉我改了哪些文件、测试结果。
> 规矩：不改记忆设计；钩子永远退出码 0、只输出一行 JSON；测试用临时的 `MIAOMORY_HOME`，不碰真实记忆；真调模型的探测要先问我；不要替我绕过宿主的信任和权限确认。
> 第 2 节和第 4.3 节里要在本机实测的事，实测完把结论写回文档。

## 附录：项目里有什么

| 目录 / 文件 | 是什么 |
|---|---|
| `src/miaomory/` | 记忆引擎。`core/` 是评测代码原样搬来的，只改了 import |
| `hosts/codex/miaomory_codex/`、`hosts/codex/plugin/` | Codex 适配层和插件骨架 |
| `hosts/claude/miaomory_claude/`、`hosts/claude/plugin/` | Claude Code 适配层和插件骨架 |
| `scripts/build_plugin.py`、`scripts/build_claude_plugin.py` | 打包成可安装的插件目录 `dist/…`，带自检 |
| `tests/` | 单元、对照、冒烟、探测。`tests/reference/` 是评测代码的原件，对照测试用它证明引擎和评测逐字节一致 |
| `docs/DESIGN.md`、`docs/IMPLEMENTATION.md`、`docs/INSTALL.md` | Codex 版的设计、实现说明、安装 |
| `docs/CLAUDE_CODE_DESIGN.md`、`docs/CLAUDE_CODE_IMPLEMENTATION.md`、`docs/INSTALL_CLAUDE_CODE.md` | Claude Code 版的设计、实现说明、安装 |
| `docs/windows/oscompat_draft.py` | 本文说的跨平台小工具草稿 |
| `evals/*.py` | 评测脚本。要配合 LongMemEval-S 评测代码和 GLM 的 key 才能跑，Windows 上不用管 |
| `install.sh` | Mac / Linux 的一条指令安装脚本，Windows 版要照它写一个 `install.ps1` |
