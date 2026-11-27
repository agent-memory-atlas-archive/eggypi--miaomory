"""python3 -m miaomory_claude <子命令>：hook、mcp、worker [--once]、doctor、models、config、open、status。"""
import argparse
import json
import os
import subprocess
import sys

from . import PLUGIN_VERSION, settings

MIN_VERSION = (2, 1, 300)


def _ver_tuple(s: str):
    import re
    m = re.search(r"(\d+)\.(\d+)\.(\d+)", s or "")
    return tuple(int(x) for x in m.groups()) if m else None


def auth_status(cfg, bin_) -> dict:
    """只读地跑一次 claude auth status，只取是否登录、登录方式、到期时间。不取邮箱等个人信息。"""
    from .print_model import child_env
    try:
        r = subprocess.run([bin_, "auth", "status"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30,
                           env=child_env(cfg, cfg["claude"].get("effort") or "low"), stdin=subprocess.DEVNULL,
                           cwd=settings.home() if os.path.isdir(settings.home()) else None)
    except Exception as e:
        return {"ok": False, "error": type(e).__name__}
    out = {"ok": r.returncode == 0}
    try:
        d = json.loads(r.stdout)
        for k in ("loggedIn", "authMethod", "loginExpiresAt", "subscriptionType"):
            if k in d:
                out[k] = d[k]
    except Exception:
        pass
    return out


def auto_memory_on() -> bool:
    from .worker import user_settings_path
    try:
        with open(user_settings_path(), encoding="utf-8") as f:
            s = json.load(f)
        return s.get("autoMemoryEnabled", True) is not False
    except Exception:
        return True


def doctor() -> dict:
    """只运行 claude --version、claude --help、claude auth status，不调模型。"""
    cfg = settings.load()
    from .print_model import ClaudePrintModel
    from .worker import blocked
    r = {"plugin_version": PLUGIN_VERSION, "python": sys.version.split()[0], "python_ok": sys.version_info >= (3, 9),
         "data_home": settings.home(), "enabled": not settings.disabled(cfg)}
    b = settings.claude_bin(cfg)
    r["claude_bin"] = b
    r["desktop_bundled_claude"] = bool(os.environ.get("CLAUDE_CODE_EXECPATH"))
    if b:
        m = ClaudePrintModel(cfg)
        caps = m.caps(b)
        r["claude_version"] = caps.get("version")
        v = _ver_tuple(caps.get("version"))
        r["claude_version_ok"] = (v >= MIN_VERSION) if v else None
        r["claude_missing_flags"] = m.missing_required(caps)
        r["claude_rejected_flags"] = caps.get("rejected") or []
        r["auth"] = auth_status(cfg, b)
    r["model"] = cfg["claude"]["model"]
    r["effort"] = cfg["claude"]["effort"]
    r["custom_auth_blocks_background"] = blocked(cfg)
    r["claude_auto_memory_on"] = auto_memory_on()
    who, info = settings.who_is_working()
    r["worker"] = who if not info else {"host": info.get("host"), "model": info.get("model"), "effort": info.get("effort")}
    from . import health
    r["health"] = health.read().get("state", "ok")
    try:
        with open(os.path.join(settings.home(), "run", "ctx", "last.json"), encoding="utf-8") as f:
            r["last_session_start"] = json.load(f)
    except Exception:
        r["last_session_start"] = None
    try:
        st = settings.engine(cfg).status()
        r["status"] = {k: st[k] for k in ("messages", "open_turns", "entity_queue", "next_due", "retry", "calls_today")}
    except Exception as e:
        r["status"] = f"unavailable: {type(e).__name__}"
    return r


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="miaomory_claude")
    sub = ap.add_subparsers(dest="cmd")
    h = sub.add_parser("hook")
    h.add_argument("event")
    h.add_argument("rest", nargs=argparse.REMAINDER)
    sub.add_parser("mcp")
    w = sub.add_parser("worker")
    w.add_argument("--once", action="store_true")
    sub.add_parser("doctor")
    sub.add_parser("models")
    sub.add_parser("status")
    sub.add_parser("open", help="在文件管理器中打开记忆文件夹")
    c = sub.add_parser("config", help="看或改配置，例如 config claude.model sonnet")
    c.add_argument("key", nargs="?")
    c.add_argument("value", nargs="?")
    a = ap.parse_args(argv)
    if a.cmd == "hook":
        from .hooks import main as hm
        return hm([a.event] + list(a.rest or []))
    if a.cmd == "mcp":
        from .mcp_server import main as mm
        return mm()
    if a.cmd == "worker":
        from .worker import run
        return run(once=a.once)
    if a.cmd == "doctor":
        print(json.dumps(doctor(), ensure_ascii=False, indent=2, default=str))
        return 0
    if a.cmd == "status":
        from .mcp_server import status_text
        eng = settings.engine()
        eng.init_home()
        print(status_text(eng))
        return 0
    if a.cmd == "open":
        from .opener import open_memory_folder
        ok, root = open_memory_folder()
        print(("已打开：" if ok else "没能自动打开，请手动前往：") + root)
        return 0 if ok else 1
    if a.cmd == "models":
        c = settings.load()["claude"]
        for n in settings.MODELS:
            print(f"{n:<8} {settings.MODEL_NOTES[n]}" + ("  ← 当前" if n == c["model"] else ""))
        if c["model"] not in settings.MODELS:
            print(f"{c['model']:<8} 完整模型名  ← 当前")
        print("推理强度：" + "、".join(settings.EFFORTS) + f"（当前 {c['effort']}）")
        return 0
    if a.cmd == "config":
        cfg = settings.load()
        if not a.key:
            print(json.dumps(cfg, ensure_ascii=False, indent=2))
            return 0
        node, parts = cfg, a.key.split(".")
        for p in parts[:-1]:
            node = node.get(p, {}) if isinstance(node, dict) else {}
        if a.value is None:
            print(json.dumps(node.get(parts[-1]) if isinstance(node, dict) else None, ensure_ascii=False))
            return 0
        try:
            val = json.loads(a.value)
        except Exception:
            val = a.value
        if a.key == "claude.model":
            if not settings.valid_model(str(val), cfg):
                print(f"模型只能是 {', '.join(settings.MODELS)}，或 claude- 开头的完整模型名；"
                      "走自己的模型网关时先设 claude.load_user_settings true", file=sys.stderr)
                return 2
            val = settings.normalize_model(str(val))
        if a.key == "claude.effort" and val not in settings.EFFORTS:
            print(f"推理强度只能是 {', '.join(settings.EFFORTS)}", file=sys.stderr)
            return 2
        settings.set_keys({a.key: val})
        print("已保存")
        return 0
    ap.print_help()
    return 0
