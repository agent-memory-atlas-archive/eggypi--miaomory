"""python3 -m miaomory_codex <子命令>（docs/DESIGN.md 6.8）：hook、mcp、worker、doctor、models、config。"""
import argparse
import json
import os
import sys

from . import settings


def _models():
    return settings.codex_models()


def doctor() -> dict:
    cfg = settings.load()
    from .exec_model import CodexExecModel
    from .spawn import worker_running
    from .worker import custom_provider
    r = {"python": sys.version.split()[0], "python_ok": sys.version_info >= (3, 9), "data_home": settings.home(),
         "enabled": not settings.disabled(cfg)}
    b = settings.codex_bin(cfg)
    r["codex_bin"] = b
    if b:
        caps = CodexExecModel(cfg).caps(b)
        r["codex_version"] = caps.get("version")
        feats = set(caps.get("features") or [])
        r["disable_features_missing"] = [f for f in cfg["codex"]["disable_features"] if feats and f not in feats]
        r["codex_memories_feature_present"] = "memories" in feats
    names = {m["name"] for m in _models()}
    r["model"] = cfg["model"]["name"]
    r["model_resolved"] = settings.resolve_model(cfg["model"]["name"])
    r["model_candidates"] = settings.model_candidates(cfg)
    r["model_in_codex_list"] = (r["model_resolved"] in names) if names else None
    r["reasoning_effort"] = cfg["model"]["reasoning_effort"]
    r["custom_model_provider_blocks_background"] = bool(cfg["codex"].get("ignore_user_config", True) and custom_provider())
    r["worker_running"] = worker_running()
    try:
        st = settings.engine(cfg).status()
        r["status"] = {k: st[k] for k in ("messages", "open_turns", "entity_queue", "next_due", "retry", "calls_today")}
    except Exception as e:
        r["status"] = f"unavailable: {type(e).__name__}"
    return r


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="miaomory_codex")
    sub = ap.add_subparsers(dest="cmd")
    h = sub.add_parser("hook")
    h.add_argument("event")
    sub.add_parser("mcp")
    w = sub.add_parser("worker")
    w.add_argument("--once", action="store_true")
    sub.add_parser("doctor")
    sub.add_parser("models")
    sub.add_parser("open", help="在文件管理器中打开记忆文件夹")
    c = sub.add_parser("config", help="看或改配置，例如 config model.name sol（自动用最新的 Sol）或 config model.name gpt-6.2-sol（固定型号）")
    c.add_argument("key", nargs="?")
    c.add_argument("value", nargs="?")
    a = ap.parse_args(argv)
    if a.cmd == "hook":
        from .hooks import main as hm
        return hm([a.event])
    if a.cmd == "mcp":
        from .mcp_server import main as mm
        return mm()
    if a.cmd == "worker":
        from .worker import run
        return run(once=a.once)
    if a.cmd == "doctor":
        print(json.dumps(doctor(), ensure_ascii=False, indent=2, default=str))
        return 0
    if a.cmd == "open":
        from .opener import open_memory_folder
        ok, root = open_memory_folder()
        print(("已打开：" if ok else "没能自动打开，请手动前往：") + root)
        return 0 if ok else 1
    if a.cmd == "models":
        name = settings.load()["model"]["name"]
        cur = settings.resolve_model(name)
        print("家族名（自动用最新的）：" + "；".join(f"{f} → {settings.resolve_model(f)}" for f in settings.FAMILIES)
              + f"。当前设置：{settings.model_label(name)}")
        for m in _models():
            if not m["visible"]:
                continue
            tag = ("  ← 当前" if m["name"] == cur else "") + ("  （推荐）" if m["name"] in settings.RECOMMENDED_MODELS else "")
            print(f"{m['name']:<20} {m['description']}{tag}")
        return 0
    if a.cmd == "config":
        cfg = settings.load(write_default=True)
        if not a.key:
            print(json.dumps(cfg, ensure_ascii=False, indent=2))
            return 0
        node, parts = cfg, a.key.split(".")
        for p in parts[:-1]:
            node = node.setdefault(p, {})
        if a.value is None:
            print(json.dumps(node.get(parts[-1]), ensure_ascii=False))
            return 0
        try:
            val = json.loads(a.value)
        except Exception:
            val = a.value
        if a.key == "model.name" and val not in settings.RECOMMENDED_MODELS and str(val).lower() not in settings.FAMILIES:
            print(f"提示：{val} 不在推荐列表里（{', '.join(settings.FAMILIES)}，或 {', '.join(settings.RECOMMENDED_MODELS)}），照样写入。", file=sys.stderr)
        if a.key == "model.reasoning_effort" and val not in settings.REASONING:
            print(f"推理强度只能是 {', '.join(settings.REASONING)}", file=sys.stderr)
            return 2
        node[parts[-1]] = val
        settings.save(cfg)
        print("已保存")
        return 0
    ap.print_help()
    return 0
