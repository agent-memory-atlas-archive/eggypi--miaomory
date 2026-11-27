"""三个钩子：SessionStart、UserPromptSubmit、Stop（docs/DESIGN.md 6.5）。

规矩：第一件事防自己触发自己；永远退出码 0；标准输出要么空、要么一行合法 JSON；8 秒自限；不调模型，不联网。
"""
import hashlib
import json
import os
from miaomory.oscompat import exit_after, utf8_stdio
import sys
import time

from . import settings
from .logs import log

HOST_NOTE = """# 记忆工具（宿主补充）
- 上面说的 memory_search、memory_get，在这里的全名是 mcp__miaomory__memory_search、mcp__miaomory__memory_get。
- 用户明确说"记住……"、告诉你称呼，或者你判断某件事以后一定用得上时，调用 remember 工具（mcp__miaomory__remember）把它交给后台。这个工具只是排队，会立刻返回，你可以直接对用户说记下了。对用户只说记下了，不要提文件名、工具名和排队。
- 用户问"你怎么知道的"时，必须用 memory_explain（mcp__miaomory__memory_explain）查出处，不能凭印象回答。
- 用户要你忘掉某件事：直接调用 forget（mcp__miaomory__forget），不用再问一遍。然后简短告诉用户已经不记这件事了，把内容称为"那件事"，不要复述原文；工具说没找到对应的记忆时如实转告。
- 密码、验证码、密钥、卡号这类内容不能记，用户要求也不行，直接说明原因。
- 用户要换后台整理记忆用的模型或推理强度时，调用 memory_settings（mcp__miaomory__memory_settings），不用再确认；不带参数可以查看当前设置和可选项。
- 用户想设置或修改称呼（怎么称呼用户、给你起什么名字）时，问清楚后调用 remember 记下，写成「用户希望被称呼为X」「用户称呼助理为Y」。
- 用户问你怎么看他、在你眼里他是什么样的人时，根据常驻内容里你对这位用户的整体理解（ALIGNMENT_SYNTHESIS.md）、用户资料（USER.md）和记忆来回答：说出具体的依据，不吹捧、不编造；了解还不多时如实说，可以说说已经知道的几点。
- 用户想自己查看或管理记忆文件时，调用 memory_open_folder（mcp__miaomory__memory_open_folder），它会在文件管理器中打开记忆文件夹。"""
ONBOARD_NOTE = """# 第一次见面（宿主补充）
- 你还不知道{gaps}。称呼很重要：在你这次回复的开头，先用用户正在用的语言问一句，比如「{question}」或 "{question_en}"，然后接着回答用户的问题，不要因为等称呼而耽误正事。只问这一次；用户不想说就算了，不要追问。
- 用户回答后，马上调用 remember（mcp__miaomory__remember）记下来，写成「用户希望被称呼为X」「用户称呼助理为Y」，之后就一直用这些称呼。"""
ONBOARD_EVERY_HOURS = 24


def app_generated(text: str) -> bool:
    """Codex 桌面版自己发的请求（比如「替用户想下一句话」），原文写明不是用户写的，不该进记忆。"""
    t = (text or "").lstrip()
    return t.startswith("This is an app-generated") or "The user did not write this message" in t[:400]


def onboarding_note(cfg, eng, now):
    """还不知道怎么称呼用户、或者用户想叫助理什么时，提醒主 Agent 自然地问一句。24 小时内最多提醒一次。"""
    if not cfg["inject"].get("onboarding", True):
        return ""
    call, agent = eng.names()
    if call and agent:
        return ""
    last = eng.db.get("host.onboardPromptedAt")
    if last:
        from datetime import datetime, timedelta
        if now - datetime.fromisoformat(last) < timedelta(hours=ONBOARD_EVERY_HOURS):
            return ""
    if any(k in r["text"] for r in eng.db.pending_requests() for k in ("称呼", "名字", "叫我", "call me", "name")):
        return ""  # 用户刚说过、还在排队等整理
    gaps = "、".join(x for x, ok in (("怎么称呼用户", call), ("用户想怎么称呼你（你的名字）", agent)) if not ok)
    question = "我该怎么称呼你？也可以给我起个名字～" if not call and not agent else ("我该怎么称呼你？" if not call else "要不要给我起个名字？")
    question_en = ("What should I call you? You can also give me a name." if not call and not agent
                   else ("What should I call you?" if not call else "Would you like to give me a name?"))
    eng.db.set("host.onboardPromptedAt", now.isoformat())
    return ONBOARD_NOTE.format(gaps=gaps, question=question, question_en=question_en)


EVENTS = {"session-start": "SessionStart", "user-prompt-submit": "UserPromptSubmit", "stop": "Stop",
          "SessionStart": "SessionStart", "UserPromptSubmit": "UserPromptSubmit", "Stop": "Stop"}


def _key(*parts) -> str:
    return hashlib.sha1("\x1f".join(str(p) for p in parts).encode("utf-8")).hexdigest()


def _skip(cfg, data) -> bool:
    if settings.internal():
        return True
    if settings.under(data.get("cwd") or "", settings.exec_cwd()):
        return True
    if settings.disabled(cfg):
        return True
    return settings.excluded(cfg, data.get("cwd") or "")


def _emit(event, text):
    sys.stdout.write(json.dumps({"hookSpecificOutput": {"hookEventName": event, "additionalContext": text}}, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def session_start(cfg, data):
    eng = settings.engine(cfg)
    eng.init_home()
    from .spawn import ensure_worker
    ensure_worker()  # 昨晚没做完的复盘会在后台补上
    if not cfg["inject"].get("session_context", True):
        return
    now = settings.now(eng)
    note = HOST_NOTE
    ob = onboarding_note(cfg, eng, now)
    if ob:
        note = note + "\n\n" + ob
    text = eng.session_context(now, with_notebook=bool(cfg["inject"].get("notebook", True)), host_note=note)
    _emit("SessionStart", text)


def user_prompt_submit(cfg, data):
    prompt = str(data.get("prompt") or "").strip()
    if not prompt:
        return
    eng = settings.engine(cfg)
    eng.init_home()
    now = settings.now(eng)
    sid = str(data.get("session_id") or "")
    tid = str(data.get("turn_id") or f"auto-{int(time.time() * 1000)}")
    if app_generated(prompt):  # 不是用户写的：不存、不注入，这一轮的回复也不存
        eng.ignore_turn(sid, tid)
        return
    from .prompt_clean import clean_prompt
    prompt = clean_prompt(prompt)  # 去掉 Codex 附在消息里的说明（比如网页批注），只留用户写的话
    ctx = eng.runtime_context(prompt, now) if cfg["inject"].get("runtime_context", True) else None  # 先检索，再存
    eng.close_stale_turns(sid, now)
    eng.record("user", prompt, now, session_id=sid, turn_id=tid, cwd=str(data.get("cwd") or ""),
               dedupe_key=_key(sid, tid, "user", prompt))
    eng.open_turn(sid, tid, now)
    from .spawn import ensure_worker
    ensure_worker()
    if ctx is not None:
        _emit("UserPromptSubmit", f"<运行时上下文>\n{ctx}\n</运行时上下文>")


def stop(cfg, data):
    eng = settings.engine(cfg)
    eng.init_home()
    now = settings.now(eng)
    sid = str(data.get("session_id") or "")
    tid = str(data.get("turn_id") or eng.latest_open_turn(sid) or "")
    if tid and eng.turn_ignored(sid, tid):
        return
    if tid and not eng.turn_has_user(sid, tid):  # UserPromptSubmit 那次没存上：从会话记录里补
        from .transcript import user_message
        um = user_message(data.get("transcript_path"), tid)
        if um and app_generated(um):
            eng.ignore_turn(sid, tid)
            return
        if um:
            from .prompt_clean import clean_prompt
            um = clean_prompt(um)
        if um:
            at = eng.turn_opened_at(sid, tid) or now
            eng.record("user", um, at, session_id=sid, turn_id=tid, cwd=str(data.get("cwd") or ""),
                       dedupe_key=_key(sid, tid, "user", um))
    msg = data.get("last_assistant_message")
    if isinstance(msg, str) and msg.strip():
        eng.record("assistant", msg.strip(), now, session_id=sid, turn_id=tid, cwd=str(data.get("cwd") or ""),
                   dedupe_key=_key(sid, tid, "assistant", msg.strip()))
    eng.close_turn(sid, tid, now)
    from .spawn import ensure_worker
    ensure_worker()


HANDLERS = {"SessionStart": session_start, "UserPromptSubmit": user_prompt_submit, "Stop": stop}


def main(argv=None) -> int:
    utf8_stdio()
    argv = sys.argv[1:] if argv is None else argv
    exit_after(8)
    try:
        if sys.version_info < (3, 9):
            return 0
        event = EVENTS.get(argv[0] if argv else "", "")
        raw = sys.stdin.read(4_000_000) if not sys.stdin.isatty() else ""
        try:
            data = json.loads(raw) if raw.strip() else {}
        except Exception:
            data = {}
        if not isinstance(data, dict):
            data = {}
        event = event or str(data.get("hook_event_name") or "")
        if event not in HANDLERS:
            return 0
        cfg = settings.load()
        if _skip(cfg, data):
            return 0
        t0 = time.time()
        HANDLERS[event](cfg, data)
        log("hooks", event, f"{(time.time() - t0) * 1000:.0f}ms")
    except BaseException as e:  # 永远退出码 0，任何异常都吞掉
        if isinstance(e, SystemExit) and e.code in (0, None):
            return 0
        log("hooks", "error", type(e).__name__, str(e)[:200])
    return 0
