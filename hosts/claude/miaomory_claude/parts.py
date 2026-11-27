"""开会话内容的切片和分片协议（docs/CLAUDE_CODE_DESIGN.md 5.3.2、5.3.3）。

Claude Code 给每个钩子的注入内容设了 1 万字上限（按 JavaScript 字符串长度，也就是 UTF-16 编码单元），超了就整段换成
「文件路径 + 前 2000 字预览」。所以同一份内容按行切成最多 N 片，由 N 个并排的 SessionStart 钩子各带一片。
带的字一个不少、顺序不变，每片只多一行 ASCII 编号（同时是恢复会话时查「注入过没有」的标记）。
"""
from miaomory.oscompat import lock_wait, unlock, pid_alive
import hashlib
import json
import os
from miaomory.oscompat import atomic_text
import re
import secrets
import shutil
import time
from typing import Callable, List, Optional, Tuple

from . import settings

LIMIT = 9500
MARK = "miaomory-context v1"
CONT = "（接上一部分，按编号顺序读）"
HEADER_RESERVE = 100  # 编号行最长约 65 个单元，留足
LOCK_WAIT_SEC = 10.0
FRESH_SEC = 10.0
TURN_WAIT_SEC = 1.5  # 按顺序退出时，每一步最多等前一片多久
KEEP_DAYS = 7
NB_TITLE = "记事本（用户说过的全部原话，按天按时间排列，括号里是消息编号）："
NB_MSG = re.compile(r"^  \d\d:\d\d .*（m\d+）$")
NB_DAY = re.compile(r"^\d{4}-\d\d-\d\d（")
NB_HEAD = re.compile(r"^（更早的 (\d+) 条超出上限没有带上，需要时用 memory_search 查）$")


def u16(s: str) -> int:
    return len(s.encode("utf-16-le")) // 2


def header(gen: str, k: int, n: int) -> str:
    return f"[{MARK} gen={gen} part {k}/{n}]" + (f"\n{CONT}" if k > 1 else "")


# ---------------------------------------------------------------- 切片
def _hard_cut(line: str, budget: int) -> List[str]:
    out, cur, n = [], [], 0
    for ch in line:
        w = 2 if ord(ch) > 0xFFFF else 1
        if n + w > budget and cur:
            out.append("".join(cur))
            cur, n = [], 0
        cur.append(ch)
        n += w
    if cur:
        out.append("".join(cur))
    return out


def split(text: str, limit: int = LIMIT) -> List[str]:
    """按行贪心装填。返回的各片拼起来（"".join）就是原文；每片加上编号行后不超过 limit。只有单独一行就超限时才硬切。"""
    budget = limit - HEADER_RESERVE
    chunks, cur, n = [], [], 0
    for line in text.splitlines(keepends=True):
        w = u16(line)
        if w > budget:
            if cur:
                chunks.append("".join(cur))
                cur, n = [], 0
            chunks.extend(_hard_cut(line, budget))
            continue
        if n + w > budget and cur:
            chunks.append("".join(cur))
            cur, n = [], 0
        cur.append(line)
        n += w
    if cur:
        chunks.append("".join(cur))
    return chunks


def drop_oldest(text: str, n: int) -> Tuple[str, int]:
    """从记事本最早的行丢起，丢 n 条用户原话；把开头那句「更早的 N 条超出上限没有带上」的条数改对。返回 (新文字, 实际丢了几条)。"""
    i = text.find(NB_TITLE)
    if i < 0:
        return text, 0
    head_part, nb = text[:i], text[i:]
    lines = nb.split("\n")
    title, rest = lines[0], lines[1:]
    prev, keep = 0, []
    for l in rest:
        m = NB_HEAD.match(l)
        if m and not keep:
            prev = int(m.group(1))
            continue
        keep.append(l)
    dropped, out = 0, []
    for l in keep:
        if dropped < n and NB_MSG.match(l):
            dropped += 1
            continue
        out.append(l)
    # 去掉已经没有消息的日期行
    clean = []
    for j, l in enumerate(out):
        if NB_DAY.match(l):
            nxt = next((x for x in out[j + 1:] if NB_DAY.match(x) or NB_MSG.match(x)), None)
            if nxt is None or NB_DAY.match(nxt):
                continue
        clean.append(l)
    total = prev + dropped
    lead = [f"（更早的 {total} 条超出上限没有带上，需要时用 memory_search 查）"] if total else []
    # 前面可能还有「天」的那种提示行，原样保留在 clean 的开头
    return head_part + "\n".join([title] + lead + clean), dropped


def fit(text: str, max_parts: int, limit: int = LIMIT) -> List[str]:
    """切片；片数超过登记数时，从记事本最早的行丢起直到装得下。绝不丢最新的。"""
    chunks = split(text, limit)
    step = 10
    while len(chunks) > max_parts:
        text, d = drop_oldest(text, step)
        if d == 0:  # 记事本已经丢空了还装不下：只留前 max_parts 片
            return chunks[:max_parts]
        chunks = split(text, limit)
        step = min(step * 2, 400)
    return chunks


def render(chunks: List[str], gen: str) -> List[str]:
    n = len(chunks)
    return [header(gen, k + 1, n) + "\n" + c for k, c in enumerate(chunks)]


HEADER_RE = re.compile(r"^\[" + re.escape(MARK) + r" gen=[0-9a-f]+ part \d+/\d+\]\n(?:" + re.escape(CONT) + r"\n)?")


def strip_header(part: str) -> str:
    return HEADER_RE.sub("", part, count=1)


# ---------------------------------------------------------------- 12 个进程怎么配合
def ctx_dir(session_id: str) -> str:
    h = hashlib.sha1(session_id.encode("utf-8")).hexdigest()[:16]
    return os.path.join(settings.home(), "run", "ctx", h)


def _atomic(path: str, text: str):
    with atomic_text(path) as f:
        f.write(text)


def _lock(path: str, wait: float):
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    if lock_wait(fd, wait):
        return fd
    os.close(fd)
    return None


def _cleanup(base: str, keep: str):
    try:
        cutoff = time.time() - KEEP_DAYS * 86400
        for name in os.listdir(base):
            p = os.path.join(base, name)
            if p != keep and os.path.isdir(p) and os.path.getmtime(p) < cutoff:
                shutil.rmtree(p, ignore_errors=True)
    except OSError:
        pass


def serve(session_id: str, k: int, registered: int, source: str, build: Callable[[], Tuple[str, Optional[str]]],
          wait: float = LOCK_WAIT_SEC) -> Tuple[Optional[str], Optional[str]]:
    """第 k 个钩子进程：返回 (自己那一片或 None, 给用户的提醒或 None)。提醒只交给第 1 片。

    同一次事件里，第一个拿到锁、发现没有可用清单的进程去拼；其余的看到刚拼好的清单、自己的编号还没被领，就直接用。
    下一次事件来时每个编号都已被领过，第一个进程必然重拼：靠「编号已被领」认出新的一次事件，不靠时间。
    """
    d = ctx_dir(session_id)
    os.makedirs(d, mode=0o700, exist_ok=True)
    fd = _lock(os.path.join(d, "lock"), wait)
    if fd is None:
        return None, None
    try:
        mp = os.path.join(d, "manifest.json")
        try:
            with open(mp, encoding="utf-8") as f:
                m = json.load(f)
        except Exception:
            m = None
        stale = (not isinstance(m, dict) or k in (m.get("claimed") or []) or time.time() - float(m.get("built_at") or 0) > FRESH_SEC
                 or m.get("source") != source)
        if stale:
            text, notice = build()
            chunks = fit(text, registered) if text else []
            gen = secrets.token_hex(3)
            parts = render(chunks, gen)
            for i, p in enumerate(parts, start=1):
                _atomic(os.path.join(d, f"part-{i}.txt"), p)
            for name in os.listdir(d):
                mm = re.match(r"^part-(\d+)\.txt$", name)
                if (mm and int(mm.group(1)) > len(parts)) or name.startswith("emitted-"):
                    os.remove(os.path.join(d, name))  # 多出来的旧片、上一次事件的「已输出」标记
            m = {"gen": gen, "built_at": time.time(), "source": source, "total": len(parts), "claimed": [k],
                 "notice": notice, "sizes": [u16(p) for p in parts]}
            _atomic(mp, json.dumps(m, ensure_ascii=False))
            _atomic(os.path.join(settings.home(), "run", "ctx", "last.json"),
                    json.dumps({"at": time.time(), "source": source, "total": len(parts), "sizes": m["sizes"],
                                "registered": registered}))
            _cleanup(os.path.dirname(d), d)
        else:
            m["claimed"] = (m.get("claimed") or []) + [k]
            _atomic(mp, json.dumps(m, ensure_ascii=False))
    finally:
        try:
            unlock(fd)
            os.close(fd)
        except OSError:
            pass
    notice = m.get("notice") if k == 1 else None
    if k <= int(m.get("total") or 0):
        try:
            with open(os.path.join(d, f"part-{k}.txt"), encoding="utf-8") as f:
                return f.read(), notice
        except OSError:
            return None, notice
    return None, notice


# ---------------------------------------------------------------- 按片号顺序退出
# 桌面版自带的 2.1.330 按钩子跑完的先后拼接各片（探测 B 实测：拼内容的那个进程最后跑完，它那片排到了最后）。
# 所以第 k 片要等第 k-1 片的进程退出之后才输出、退出：不管 Claude Code 按登记顺序还是按跑完的先后拼，顺序都对。
def _flag(session_id: str, gen: str, k: int) -> str:
    return os.path.join(ctx_dir(session_id), f"emitted-{gen}-{k}")


def gen_of(part: str) -> Optional[str]:
    """从这一片自己的编号行里取 gen，不再去读清单（清单可能已经被下一次事件重拼了）。"""
    m = re.match(r"^\[" + re.escape(MARK) + r" gen=([0-9a-f]+) part ", part or "")
    return m.group(1) if m else None


def wait_turn(session_id: str, k: int, gen: Optional[str], wait: float = TURN_WAIT_SEC):
    """等第 k-1 片的进程输出完并且退出。等不到就算了（宁可顺序乱，也不丢内容）。"""
    if k <= 1 or not gen:
        return
    flag = _flag(session_id, gen, k - 1)
    t0 = time.time()
    while not os.path.exists(flag):
        if time.time() - t0 > wait:
            return
        time.sleep(0.01)
    try:
        with open(flag, encoding="utf-8") as f:
            pid = int(f.read().strip() or 0)
    except (OSError, ValueError):
        pid = 0
    t0 = time.time()
    while pid and time.time() - t0 < wait:
        if not pid_alive(pid):
            break
        time.sleep(0.01)
    time.sleep(0.02)


def mark_emitted(session_id: str, k: int, gen: Optional[str]):
    if not gen:
        return
    try:
        _atomic(_flag(session_id, gen, k), str(os.getpid()))
    except OSError:
        pass
