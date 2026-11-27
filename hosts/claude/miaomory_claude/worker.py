"""后台进程：全机一个（和 Codex 版同一把文件锁），按时间执行到点的流程，没活了自己退出（docs/CLAUDE_CODE_DESIGN.md 4.2）。

拿到锁后写 run/worker.json（进程号、宿主、模型、强度、启动时间），退出时删掉；别人据此知道现在是哪一边在整理。
"""
from miaomory.oscompat import try_lock, unlock
import json
import os
from miaomory.oscompat import atomic_text
import time

from . import settings
from .logs import log
from .print_model import ClaudePrintModel
from .spawn import lock_path


def acquire():
    p = lock_path()
    os.makedirs(os.path.dirname(p), exist_ok=True)
    fd = os.open(p, os.O_RDWR | os.O_CREAT, 0o600)
    if not try_lock(fd):
        os.close(fd)
        return None
    return fd


def user_settings_path() -> str:
    return os.path.join(os.path.expanduser(os.environ.get("CLAUDE_CONFIG_DIR") or "~/.claude"), "settings.json")


def custom_auth() -> bool:
    """用户在 Claude Code 设置里配了 apiKeyHelper、公司网关或云厂商（7.6）：后台调用不读用户设置，会改走订阅登录，
    把对话发到用户平时不用的去处。这种情况先停下，除非用户把 claude.load_user_settings 打开。只看键，不读值。"""
    try:
        with open(user_settings_path(), encoding="utf-8") as f:
            s = json.load(f)
    except Exception:
        return False
    if not isinstance(s, dict):
        return False
    if s.get("apiKeyHelper"):
        return True
    env = s.get("env") if isinstance(s.get("env"), dict) else {}
    return any(k in ("ANTHROPIC_BASE_URL", "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN") or k.startswith("CLAUDE_CODE_USE_") for k in env)


def blocked(cfg) -> bool:
    return not cfg["claude"].get("load_user_settings") and custom_auth()


def write_info(model):
    info = {"pid": os.getpid(), "host": settings.HOST, "model": model.name, "effort": model.effort, "started_at": time.time()}
    p = settings.worker_info_path()
    try:
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with atomic_text(p) as f:
            json.dump(info, f)
    except OSError:
        pass


def remove_info():
    p = settings.worker_info_path()
    try:
        with open(p, encoding="utf-8") as f:
            if json.load(f).get("pid") != os.getpid():
                return
        os.remove(p)
    except Exception:
        pass


def refresh_model(model) -> None:
    """每一轮重新读配置：用户在对话里改了记忆模型或推理强度，常驻的后台进程不用重启就生效。"""
    try:
        old = (model.name, model.effort)
        model.cfg = settings.load()
        if (model.name, model.effort) != old:
            write_info(model)
    except Exception:
        pass


def run(once=False) -> int:
    cfg = settings.load()
    if settings.disabled(cfg) or settings.internal():
        return 0
    fd = acquire()
    if fd is None:
        log("worker", "another worker is running")
        return 0
    try:
        model = ClaudePrintModel(cfg, log=lambda *a: log("worker", *a))
        write_info(model)
        eng = settings.engine(cfg, model=model)
        eng.init_home()
        stop = blocked(cfg)
        if stop:
            log("worker", "custom auth in Claude Code settings; set claude.load_user_settings=true to enable")
        forget_after = 0.0
        while True:
            refresh_model(model)
            now = settings.now(eng)
            if not stop:
                if time.time() >= forget_after:
                    try:
                        eng.process_forgets(now)
                    except BaseException as e:  # 遗忘遇到暂时性失败：留在队列里，5 分钟后再试
                        if isinstance(e, (KeyboardInterrupt, SystemExit)):
                            raise
                        forget_after = time.time() + 300
                        log("worker", "forget deferred", type(e).__name__, getattr(e, "kind", ""))
                try:
                    for item in eng.advance(now):
                        log("worker", item["job"], item["status"], item.get("model_calls", 0), item["logical_at"])
                except Exception as e:
                    log("worker", "cycle error", type(e).__name__, str(e)[:200])
            if once or stop:
                return 0
            if not eng.has_pending_work(now):
                log("worker", "no pending work, exit")
                return 0
            nd = eng.next_due(now)
            wait = 30.0
            if nd:
                wait = max(1.0, min(30.0, (nd[0] - now).total_seconds()))
            time.sleep(wait)
    finally:
        remove_info()
        try:
            unlock(fd)
            os.close(fd)
        except OSError:
            pass
