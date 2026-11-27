"""后台进程：全机一个（文件锁），按时间执行到点的流程，没活了自己退出（docs/DESIGN.md 4.4）。"""
from miaomory.oscompat import try_lock, unlock
import os
import time
from datetime import datetime, timedelta

from . import settings
from .exec_model import CodexExecModel
from .logs import log
from .spawn import lock_path


def acquire():
    p = lock_path()
    os.makedirs(os.path.dirname(p), exist_ok=True)
    fd = os.open(p, os.O_RDWR | os.O_CREAT, 0o600)
    if not try_lock(fd):
        os.close(fd)
        return None
    return fd


def custom_provider() -> bool:
    """用户配了自定义模型提供方时，后台调用不读用户配置会改走默认提供方（9.1 第 15 条）：这种情况先停下。"""
    p = os.path.join(os.path.expanduser(os.environ.get("CODEX_HOME") or "~/.codex"), "config.toml")
    try:
        for line in open(p, encoding="utf-8"):
            s = line.strip()
            if s.startswith("model_provider") and "=" in s and "openai" not in s.split("=", 1)[1]:
                return True
    except OSError:
        pass
    return False


def refresh_model(model) -> None:
    """每一轮重新读配置：用户在对话里改了记忆模型或推理强度，常驻的后台进程不用重启就生效。"""
    try:
        cfg = settings.load()
        model.cfg = cfg
        model.name = cfg["model"]["name"]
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
        model = CodexExecModel(cfg, log=lambda *a: log("worker", *a))
        eng = settings.engine(cfg, model=model)
        eng.init_home()
        blocked = cfg["codex"].get("ignore_user_config", True) and custom_provider()
        if blocked:
            log("worker", "custom model_provider in ~/.codex/config.toml; set codex.ignore_user_config=false to enable")
        forget_after = 0.0
        while True:
            refresh_model(model)
            now = settings.now(eng)
            if not blocked:
                if time.time() >= forget_after:
                    try:
                        eng.process_forgets(now)
                    except BaseException as e:  # 遗忘遇到暂时性失败：留在队列里，5 分钟后再试
                        if isinstance(e, (KeyboardInterrupt, SystemExit)):
                            raise
                        forget_after = time.time() + 300
                        log("worker", "forget deferred", type(e).__name__)
                try:
                    for item in eng.advance(now):
                        log("worker", item["job"], item["status"], item.get("model_calls", 0), item["logical_at"])
                except Exception as e:
                    log("worker", "cycle error", type(e).__name__, str(e)[:200])
            if once or blocked:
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
        try:
            unlock(fd)
            os.close(fd)
        except OSError:
            pass
