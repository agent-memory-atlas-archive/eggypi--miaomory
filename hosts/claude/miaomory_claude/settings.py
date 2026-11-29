"""读配置、定位数据目录、找 claude 可执行文件、决定「现在」（docs/CLAUDE_CODE_DESIGN.md 第 8 节）。

和 Codex 版共用 ~/.miaomory/config.json：Claude Code 版只读写自己的 claude 一节和 inject 里新加的两项，
写的时候只做定点修改，不把默认值写进文件（8.2）。
"""
import copy
import json
import os
from miaomory.oscompat import atomic_text
from miaomory.oscompat import under, windows_binary, pid_alive
import re
import shutil
from datetime import datetime
from typing import Optional, Tuple

from miaomory import NAME
from miaomory.config import HostOptions

ENV = NAME.upper()
HOST = "claude"
SID_PREFIX = "claude:"
MODELS = ["haiku", "sonnet", "opus", "fable"]
MODEL_NOTES = {"haiku": "快、便宜（默认）", "sonnet": "日常主力，更稳，额度用得多",
               "opus": "复杂推理，不建议：整理记忆用便宜模型不掉分", "fable": "最强，同上，不建议"}
EFFORTS = ["low", "medium", "high"]
EFFORT_NOTES = {"low": "默认，最快最省", "medium": "中", "high": "高，更费额度"}
FULL_ID = re.compile(r"^claude-[a-z0-9][a-z0-9.\-]{2,60}$")
# 用户走自己的模型网关（claude.load_user_settings 打开）时，网关里的模型名长什么样都有：GLM-5.3-Flash、deepseek/deepseek-v4.1-flash……
GATEWAY_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/@\-]{1,100}$")
GATEWAY_HINT = "开源模型建议用 Flash 类，例如 GLM-5.3-Flash、DeepSeek-V4.1-Flash（要写成你的网关认得的模型名）"

# 和 Codex 版含义相同的共用项，默认值照 Codex 版（hosts/codex/miaomory_codex/settings.py）
DEFAULTS = {
    "version": 1,
    "enabled": True,
    "timezone": "system",
    "model": {"call_timeout_sec": 240, "max_calls_per_day": 300},
    "claude": {
        "bin": "",
        "model": "haiku",
        "effort": "low",
        "fallback": ["sonnet"],
        "system_channel": "file",
        "load_user_settings": False,
        "auth_env": "stored-login",
        "max_retries": 2,
        "extra_args": [],
    },
    "capture": {"exclude_cwd": [], "turn_open_timeout_min": 120},
    "inject": {"session_context": True, "notebook": True, "runtime_context": True, "answer_lang_hint": True, "onboarding": True,
               "notebook_refresh": "session_start", "on_resume": "auto", "health_notice": True},
    "schedule": {"book_early": True, "flush_before_nightly": True, "deepen": False, "deepen_weekly": True},
}


def home() -> str:
    return os.path.abspath(os.path.expanduser(os.environ.get(f"{ENV}_HOME") or f"~/.{NAME}"))


def config_path() -> str:
    return os.path.join(home(), "config.json")


def _merge(base, over):
    out = copy.deepcopy(base)
    for k, v in (over or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


def _raw() -> dict:
    try:
        with open(config_path(), encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def load() -> dict:
    """默认值和文件合并后的配置。文件不存在时不写任何东西（8.2）。"""
    return _merge(DEFAULTS, _raw())


def set_keys(updates: dict):
    """定点修改：只改 updates 里的键（形如 "claude.model"），文件里其余的内容原样保留。先写临时文件再改名。"""
    raw = _raw() if os.path.exists(config_path()) else {}
    for key, val in updates.items():
        node, parts = raw, key.split(".")
        for p in parts[:-1]:
            if not isinstance(node.get(p), dict):
                node[p] = {}
            node = node[p]
        node[parts[-1]] = val
    os.makedirs(home(), exist_ok=True)
    p = config_path()
    with atomic_text(p) as f:
        json.dump(raw, f, ensure_ascii=False, indent=2)


def disabled(cfg: dict) -> bool:
    return os.environ.get(f"{ENV}_DISABLE") == "1" or not cfg.get("enabled", True)


def internal() -> bool:
    return os.environ.get(f"{ENV}_INTERNAL") == "1"


def host_options(cfg: dict) -> HostOptions:
    return HostOptions(timezone=cfg.get("timezone") or "system",
                       book_early=bool(cfg["schedule"].get("book_early", True)),
                       flush_before_nightly=bool(cfg["schedule"].get("flush_before_nightly", True)),
                       deepen=bool(cfg["schedule"].get("deepen", False)),
                       deepen_weekly=bool(cfg["schedule"].get("deepen_weekly", True)),
                       turn_open_timeout_min=int(cfg["capture"].get("turn_open_timeout_min", 120)),
                       notebook_refresh=cfg["inject"].get("notebook_refresh", "session_start"),
                       answer_lang_hint=bool(cfg["inject"].get("answer_lang_hint", True)),
                       max_calls_per_day=int(cfg["model"].get("max_calls_per_day", 300)))


def test_now() -> Optional[datetime]:
    if os.environ.get(f"{ENV}_TEST_MODE") == "1" and os.environ.get(f"{ENV}_TEST_NOW"):
        return datetime.fromisoformat(os.environ[f"{ENV}_TEST_NOW"])
    return None


def now(engine) -> datetime:
    return test_now() or engine.local_now()


def exec_cwd() -> str:
    """后台调用的工作目录，和 Codex 版是同一个：两边的钩子见到这个 cwd 都会退出。"""
    return os.path.join(home(), "run", "exec-cwd")


def excluded(cfg: dict, cwd: str) -> bool:
    import fnmatch
    for pat in cfg["capture"].get("exclude_cwd") or []:
        pat = os.path.expanduser(pat)
        if fnmatch.fnmatch(cwd or "", pat) or under(cwd, pat):
            return True
    return False


KNOWN_BINS = ("~/.local/bin/claude", "/opt/homebrew/bin/claude", "/usr/local/bin/claude", "~/.claude/local/claude")


def claude_bin(cfg: dict) -> Optional[str]:
    """找 claude（7.6）：MIAOMORY_CLAUDE_BIN → 配置 → PATH → 常见位置 → 桌面版自带的那份（最后才用）。"""
    for c in (os.environ.get(f"{ENV}_CLAUDE_BIN"), cfg["claude"].get("bin")):
        if c and os.path.exists(os.path.expanduser(c)):
            if os.name == "nt":
                return windows_binary("claude", c)
            return os.path.expanduser(c)
    if os.name == "nt":
        native = windows_binary("claude")
        bundled = os.environ.get("CLAUDE_CODE_EXECPATH")
        return native or (windows_binary("claude", bundled) if bundled else None)
    w = shutil.which("claude")
    if w:
        return w
    for c in KNOWN_BINS:
        c = os.path.expanduser(c)
        if os.path.exists(c):
            return c
    c = os.environ.get("CLAUDE_CODE_EXECPATH")
    if c and os.path.exists(c):
        return c
    return None


def engine(cfg: Optional[dict] = None, model=None):
    from miaomory.engine import MemoryEngine
    cfg = cfg or load()
    return MemoryEngine(home(), host_options(cfg), model=model)


# ---------------------------------------------------------------- 谁在整理（4.2）
def worker_info_path() -> str:
    return os.path.join(home(), "run", "worker.json")


def who_is_working() -> Tuple[str, Optional[dict]]:
    """("none" | "claude" | "other", worker.json 的内容)。锁被占着而 worker.json 不存在或进程号对不上，就是 Codex 版在跑。"""
    from .spawn import worker_running
    if not worker_running():
        return "none", None
    try:
        with open(worker_info_path(), encoding="utf-8") as f:
            info = json.load(f)
        if pid_alive(info.get("pid")) and info.get("host") == HOST:
            return "claude", info
    except Exception:
        pass
    return "other", None


def working_line() -> str:
    who, info = who_is_working()
    if who == "claude":
        return f"现在是 Claude Code 这边的后台在整理，用 {info.get('model')}，推理强度 {info.get('effort')}。"
    if who == "other":
        return "现在是 Codex 那边的后台在整理（用它自己的模型设置）。两边共用一份记忆，谁先拉起谁整理。"
    return "后台现在没有在整理（有新对话时会自动拉起）。"


# ---------------------------------------------------------------- 记忆用的模型（命令行和 memory_settings 工具共用）
def gateway(cfg: Optional[dict] = None) -> bool:
    """后台整理是否走用户在 Claude Code 里配的模型网关（读用户设置、继承网关的环境变量）。"""
    return bool((cfg or load())["claude"].get("load_user_settings"))


def valid_model(m: str, cfg: Optional[dict] = None) -> bool:
    if m.lower() in MODELS or FULL_ID.match(m.lower()):
        return True
    return gateway(cfg) and bool(GATEWAY_ID.match(m))


def normalize_model(m: str) -> str:
    """别名和 claude- 开头的统一小写；网关里的模型名照用户给的大小写原样保存。"""
    return m.lower() if (m.lower() in MODELS or FULL_ID.match(m.lower())) else m


def describe_model(cfg: dict) -> str:
    c = cfg["claude"]
    lines = [f"后台整理记忆当前用 {c['model']}，推理强度 {c.get('effort', 'low')}。",
             ("你的 Claude Code 走自己的模型网关：可以填网关里的任何模型名。" + GATEWAY_HINT + "。"
              if gateway(cfg) else
              "可选模型：" + "；".join(f"{n}（{MODEL_NOTES[n]}）" for n in MODELS) + "；也可以填 claude- 开头的完整模型名。"),
             "推理强度可选：" + "；".join(f"{r}（{EFFORT_NOTES[r]}）" for r in EFFORTS),
             working_line(),
             "这只影响后台整理记忆，不影响你自己回答用的模型。"]
    return "\n".join(lines)


def change_model(model: Optional[str] = None, effort: Optional[str] = None):
    """改记忆用的模型和推理强度。返回 (成功与否, 给主 Agent 看的话)。不在可选范围里的拒绝，什么都不改。"""
    model = (model or "").strip() or None
    effort = (effort or "").strip().lower() or None
    if effort and effort not in EFFORTS:
        return False, f"推理强度只能是 {'、'.join(EFFORTS)}，没有改动。"
    if model and not valid_model(model):
        return False, (f"{model} 不是可选的模型，没有改动。可选：{'、'.join(MODELS)}，或 claude- 开头的完整模型名。"
                       "如果用户的 Claude Code 接的是自己的模型网关或开源模型，要先在安装时用 --claude-model 指定，"
                       "或让用户把 Miaomory 配置里的 claude.load_user_settings 设为 true。")
    model = normalize_model(model) if model else None
    if not model and not effort:
        return True, describe_model(load())
    upd = {}
    if model:
        upd["claude.model"] = model
    if effort:
        upd["claude.effort"] = effort
    set_keys(upd)
    c = load()["claude"]
    who, _ = who_is_working()
    tail = ("下一次整理就生效。" if who != "other"
            else "不过现在是 Codex 那边的后台在整理，要等下次由 Claude Code 拉起整理时才用上新的设置。")
    return True, (f"已改好：后台整理记忆现在用 {c['model']}，推理强度 {c['effort']}，{tail}"
                  "这只影响后台整理记忆，不影响你自己回答用的模型。请简短告诉用户改好了。")
