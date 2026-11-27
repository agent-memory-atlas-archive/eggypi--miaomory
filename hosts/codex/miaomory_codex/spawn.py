"""看一眼后台进程在不在，不在就拉起一个分离的（docs/DESIGN.md 4.4）。"""
from miaomory.oscompat import lock_held, spawn_detached
import os
import sys

from . import settings
from .logs import log

LIB = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # miaomory_codex 所在的目录（插件里是 lib/）


def lock_path() -> str:
    return os.path.join(settings.home(), "run", "worker.lock")


def worker_running() -> bool:
    return lock_held(lock_path())


def ensure_worker() -> bool:
    """需要时拉起后台进程。返回是否真的拉起了一个。测试里设 MIAOMORY_NO_SPAWN=1 关掉。"""
    if os.environ.get(f"{settings.ENV}_NO_SPAWN") == "1" or settings.internal():
        return False
    if worker_running():
        return False
    try:
        logdir = os.path.join(settings.home(), "logs")
        os.makedirs(logdir, exist_ok=True)
        env = dict(os.environ)
        env["PYTHONPATH"] = LIB + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
        with open(os.path.join(logdir, "worker.out"), "ab") as out:
            spawn_detached([sys.executable, "-m", "miaomory_codex", "worker"], env=env, cwd=settings.home(), out=out)
        log("hooks", "spawned worker")
        return True
    except Exception as e:
        log("hooks", "spawn failed", type(e).__name__)
        return False
