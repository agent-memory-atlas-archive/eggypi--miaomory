"""后台整理不动时提醒用户（docs/CLAUDE_CODE_DESIGN.md 5.3.6）。

后台进程遇到 auth（没登录、登录过期）或 quota（额度用完、限流）时写 run/health.json，恢复后改回 ok。
开会话时拼内容的那个钩子进程读它：持续 30 分钟以上、24 小时内没提醒过，就给用户一句 systemMessage（模型看不到）。
"""
import json
import os
from miaomory.oscompat import atomic_text
import time

from . import settings

NOTICE_AFTER_SEC = 30 * 60
NOTICE_EVERY_SEC = 24 * 3600
MESSAGES = {
    "auth": "Miaomory：后台整理暂停了，Claude Code 的登录过期或没有登录。对话照常在记。在终端里运行 claude auth login 后会自动补上。",
    "quota": "Miaomory：后台整理暂停了，Claude Code 的额度用完了。对话照常在记，额度恢复后会自动补上。",
}
KIND_TO_STATE = {"auth": "auth", "quota": "quota", "rate_limit": "quota"}


def path() -> str:
    return os.path.join(settings.home(), "run", "health.json")


def clock() -> float:
    """测试里跟着 MIAOMORY_TEST_NOW 走，平时是墙上时间。"""
    t = settings.test_now()
    return t.timestamp() if t else time.time()


def read() -> dict:
    try:
        with open(path(), encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {"state": "ok"}
    except Exception:
        return {"state": "ok"}


def _write(d: dict):
    p = path()
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with atomic_text(p) as f:
        json.dump(d, f, ensure_ascii=False)


def mark(kind: str):
    """记一次失败或恢复。kind 是 ok、auth、quota、rate_limit；别的种类不改状态。"""
    try:
        cur = read()
        if kind == "ok":
            if cur.get("state", "ok") != "ok":
                _write({"state": "ok", "since": clock(), "notified_at": cur.get("notified_at")})
            return
        state = KIND_TO_STATE.get(kind)
        if not state:
            return
        if cur.get("state") == state:
            return  # 持续中：保留最早的时间和上次提醒的时间
        _write({"state": state, "since": clock(), "notified_at": cur.get("notified_at")})
    except Exception:
        pass


def notice(cfg: dict):
    """开会话时要不要提醒用户。要提醒就返回那句话，并记下提醒的时间。"""
    if not cfg["inject"].get("health_notice", True):
        return None
    try:
        cur = read()
        state = cur.get("state", "ok")
        if state not in MESSAGES:
            return None
        now = clock()
        if now - float(cur.get("since") or now) < NOTICE_AFTER_SEC:
            return None
        if cur.get("notified_at") and now - float(cur["notified_at"]) < NOTICE_EVERY_SEC:
            return None
        cur["notified_at"] = now
        _write(cur)
        return MESSAGES[state]
    except Exception:
        return None
