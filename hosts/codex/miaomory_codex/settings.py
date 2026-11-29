"""读配置、定位数据目录、找 codex 可执行文件、决定「现在」（docs/DESIGN.md 第 5 节）。"""
import copy
import json
import os
from miaomory.oscompat import atomic_text
from miaomory.oscompat import under, windows_binary
import re
import shutil
from datetime import datetime
from typing import Optional

from miaomory import NAME
from miaomory.config import HostOptions

ENV = NAME.upper()
RECOMMENDED_MODELS = ["gpt-6-luna", "gpt-6.2-sol", "gpt-6.1-terra", "gpt-6.2-astra"]
MODEL_NOTES = {"gpt-6-luna": "快、便宜（默认，相当于 mini 那一档）", "gpt-6.2-sol": "日常主力，更稳，用量更高",
               "gpt-6.1-terra": "高效档", "gpt-6.2-astra": "最强，但贵，不建议：整理记忆用便宜模型不掉分"}
# 家族名：写 luna 就是「自动用本机 Codex 模型表里最新的 Luna」，型号换代不用改配置（2026-11-23 用户要求）。
# 模型表读不到时，用这里的型号。
FAMILIES = {"luna": "gpt-6-luna", "sol": "gpt-6.2-sol", "terra": "gpt-6.1-terra", "astra": "gpt-6.2-astra"}
FAMILY_NOTES = {"luna": "快、便宜（默认，相当于 mini 那一档）", "sol": "日常主力，更稳，用量更高", "terra": "高效档",
                "astra": "最强，但贵，不建议：整理记忆用便宜模型不掉分"}
FAMILY_RE = re.compile(r"^gpt-(\d+(?:\.\d+)*)-([a-z]+)$")
REASONING = ["low", "medium", "high"]
REASONING_NOTES = {"low": "默认，最省", "medium": "中", "high": "高，更费额度"}
DISABLE_FEATURES = ["hooks", "plugins", "apps", "shell_tool", "multi_agent", "memories", "goals", "tool_suggest",
                    "skill_search", "image_generation", "view_image", "browser_use", "computer_use", "sleep_tool"]

DEFAULTS = {
    "version": 1,
    "enabled": True,
    "timezone": "system",
    "model": {
        "name": "luna",
        "reasoning_effort": "low",
        "fallback": ["sol"],
        "call_timeout_sec": 240,
        "max_calls_per_day": 300,
        "system_channel": "developer",
        "output_mode": "plain",
    },
    "codex": {
        "bin": "",
        "ignore_user_config": True,
        "disable_features": DISABLE_FEATURES,
        "extra_args": [],
    },
    "capture": {"exclude_cwd": [], "turn_open_timeout_min": 120},
    "inject": {"session_context": True, "notebook": True, "runtime_context": True, "answer_lang_hint": True, "onboarding": True,
               "notebook_refresh": "session_start"},
    "schedule": {"book_early": True, "flush_before_nightly": True, "deepen": False, "deepen_weekly": True},
}


def home() -> str:
    return os.path.abspath(os.path.expanduser(os.environ.get(f"{ENV}_HOME") or f"~/.{NAME}"))


def _merge(base, over):
    out = copy.deepcopy(base)
    for k, v in (over or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


def load(write_default=False) -> dict:
    p = os.path.join(home(), "config.json")
    user = {}
    if os.path.exists(p):
        try:
            user = json.load(open(p, encoding="utf-8"))
        except Exception:
            user = {}
    elif write_default:
        try:
            os.makedirs(home(), exist_ok=True)
            with open(p, "w", encoding="utf-8") as f:
                json.dump(DEFAULTS, f, ensure_ascii=False, indent=2)
            os.chmod(p, 0o600)
        except OSError:
            pass
    return _merge(DEFAULTS, user)


def save(cfg: dict):
    p = os.path.join(home(), "config.json")
    os.makedirs(home(), exist_ok=True)
    with atomic_text(p) as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)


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
    return os.path.join(home(), "run", "exec-cwd")


def excluded(cfg: dict, cwd: str) -> bool:
    import fnmatch
    for pat in cfg["capture"].get("exclude_cwd") or []:
        pat = os.path.expanduser(pat)
        if fnmatch.fnmatch(cwd or "", pat) or under(cwd, pat):
            return True
    return False


def codex_bin(cfg: dict) -> Optional[str]:
    for c in (os.environ.get(f"{ENV}_CODEX_BIN"), cfg["codex"].get("bin"), os.environ.get("CODEX_CLI_PATH")):
        if c and os.path.exists(os.path.expanduser(c)):
            if os.name == "nt":
                return windows_binary("codex", c)
            return os.path.expanduser(c)
    if os.name == "nt":
        return windows_binary("codex")
    w = shutil.which("codex")
    if w:
        return w
    for c in ("/opt/homebrew/bin/codex", "/usr/local/bin/codex", "~/.local/bin/codex"):
        c = os.path.expanduser(c)
        if os.path.exists(c):
            return c
    return None


def engine(cfg: Optional[dict] = None, model=None):
    from miaomory.engine import MemoryEngine
    cfg = cfg or load()
    return MemoryEngine(home(), host_options(cfg), model=model)


# ---------------------------------------------------------------- 记忆用的模型（命令行和 memory_settings 工具共用）
def codex_models() -> list:
    """本机 Codex 模型表里界面上可见的模型（读 ~/.codex/models_cache.json，只读）。读不到就是空列表。"""
    p = os.path.join(os.path.expanduser(os.environ.get("CODEX_HOME") or "~/.codex"), "models_cache.json")
    try:
        data = json.load(open(p, encoding="utf-8"))
    except Exception:
        return []
    items = data.get("models") if isinstance(data, dict) else data
    out = []
    for m in items or []:
        if isinstance(m, dict):
            slug = m.get("slug") or m.get("id") or m.get("model")
            if slug:
                out.append({"name": slug, "visible": m.get("visibility", "list") != "hide",
                            "description": (m.get("description") or "")[:80]})
    return out


def _version(v: str) -> tuple:
    return tuple(int(x) for x in v.split("."))


def family_of(name: str) -> Optional[str]:
    """luna、sol 这类家族名本身，或 gpt-6-luna 这类完整型号所属的家族。认不出就是 None。"""
    name = (name or "").strip().lower()
    if name in FAMILIES:
        return name
    m = FAMILY_RE.match(name)
    return m.group(2) if m and m.group(2) in FAMILIES else None


def newest_in_family(family: str) -> str:
    """本机 Codex 模型表里这个家族版本号最大的可见型号；模型表读不到或没有，就用 FAMILIES 里的默认型号。"""
    best = None
    for x in codex_models():
        m = FAMILY_RE.match(x["name"])
        if x["visible"] and m and m.group(2) == family:
            v = _version(m.group(1))
            if best is None or v > best[0]:
                best = (v, x["name"])
    return best[1] if best else FAMILIES[family]


def resolve_model(name: str) -> str:
    """家族名换成当下最新的型号；完整型号原样返回（用户固定了这个型号）。"""
    n = (name or "").strip()
    return newest_in_family(n.lower()) if n.lower() in FAMILIES else n


def model_candidates(cfg: dict) -> list:
    """一次调用依次尝试的型号：首选 → 首选是写死的型号且下架了时，同一家族最新的 → 备选。去重，保持顺序。"""
    m = cfg["model"]
    out = [resolve_model(m["name"])]
    fam = family_of(m["name"])
    if fam:
        out.append(newest_in_family(fam))
    out += [resolve_model(x) for x in (m.get("fallback") or [])]
    seen, uniq = set(), []
    for x in out:
        if x and x not in seen:
            seen.add(x)
            uniq.append(x)
    return uniq


def model_label(name: str) -> str:
    n = (name or "").strip()
    if n.lower() in FAMILIES:
        return f"{n}（自动用最新的 {n.capitalize()}，现在是 {resolve_model(n)}）"
    return f"{n}（固定这个型号）" if family_of(n) else n


def describe_model(cfg: dict) -> str:
    m = cfg["model"]
    lines = [f"后台整理记忆当前用 {model_label(m['name'])}，推理强度 {m.get('reasoning_effort', 'low')}。",
             "可选模型：" + "；".join(f"{f}（{FAMILY_NOTES[f]}，自动用最新的，现在是 {resolve_model(f)}）" for f in FAMILIES)
             + "。也可以写完整型号固定下来，比如 " + "、".join(RECOMMENDED_MODELS),
             "推理强度可选：" + "；".join(f"{r}（{REASONING_NOTES[r]}）" for r in REASONING),
             "这只影响后台整理记忆，不影响你自己回答用的模型。"]
    return "\n".join(lines)


def change_model(model: Optional[str] = None, effort: Optional[str] = None):
    """改记忆用的模型和推理强度。返回 (成功与否, 给主 Agent 看的话)。不在可选范围里的拒绝，什么都不改。"""
    cfg = load(write_default=True)
    model = (model or "").strip() or None
    effort = (effort or "").strip().lower() or None
    if effort and effort not in REASONING:
        return False, f"推理强度只能是 {'、'.join(REASONING)}，没有改动。"
    if model and model.lower() in FAMILIES:
        model = model.lower()
    if model and model not in FAMILIES:
        known = {x["name"] for x in codex_models() if x["visible"]}
        if model not in RECOMMENDED_MODELS and model not in known:
            return False, (f"本机 Codex 里没有 {model} 这个模型，没有改动。可选：{'、'.join(FAMILIES)}（自动用最新的），"
                           f"或者完整型号 {'、'.join(RECOMMENDED_MODELS)}"
                           + (f"；本机还能看到：{'、'.join(sorted(known - set(RECOMMENDED_MODELS)))}" if known - set(RECOMMENDED_MODELS) else "") + "。")
    if not model and not effort:
        return True, describe_model(cfg)
    if model:
        cfg["model"]["name"] = model
        first = resolve_model(model)
        fb = [x for x in (cfg["model"].get("fallback") or []) if x != model and resolve_model(x) != first]
        cfg["model"]["fallback"] = fb or ([f for f in FAMILIES if resolve_model(f) != first][:1])
    if effort:
        cfg["model"]["reasoning_effort"] = effort
    save(cfg)
    m = cfg["model"]
    return True, (f"已改好：后台整理记忆现在用 {model_label(m['name'])}，推理强度 {m['reasoning_effort']}，下一次整理就生效。"
                  "这只影响后台整理记忆，不影响你自己回答用的模型。请简短告诉用户改好了。")
