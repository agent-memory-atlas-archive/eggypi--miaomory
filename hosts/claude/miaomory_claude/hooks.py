"""三个钩子：SessionStart（12 片并排注入）、UserPromptSubmit、Stop（docs/CLAUDE_CODE_DESIGN.md 第 5 节）。

规矩：第一件事防自己触发自己；永远退出码 0；标准输出要么空、要么一行合法 JSON；自限时间；不调模型，不联网。
只在一种情况下输出 systemMessage（后台整理停了太久，5.3.6），绝不输出 decision、continue，绝不用退出码 2。
"""
import hashlib
import json
import os
from miaomory.oscompat import exit_after, utf8_stdio
import sys
import time

from . import settings
from .logs import log

FULL = "mcp__plugin_miaomory_miaomory__"
HOST_NOTE = f"""# 记忆工具（宿主补充）
- 上面说的 memory_search、memory_get，在这里的全名是 {FULL}memory_search、{FULL}memory_get。下面提到的工具，全名都是 {FULL} 加工具名。
- 用户明确说"记住……"、告诉你称呼，或者你判断某件事以后一定用得上时，调用 remember 工具（{FULL}remember）把它交给后台。这个工具只是排队，会立刻返回，你可以直接对用户说记下了。对用户只说记下了，不要提文件名、工具名和排队。
- 用户问"你怎么知道的"时，必须用 memory_explain（{FULL}memory_explain）查出处，不能凭印象回答。
- 用户要你忘掉某件事：直接调用 forget（{FULL}forget），不用再问一遍。然后简短告诉用户已经不记这件事了，把内容称为"那件事"，不要复述原文；工具说没找到对应的记忆时如实转告。
- 密码、验证码、密钥、卡号这类内容不能记，用户要求也不行，直接说明原因。
- 用户要换后台整理记忆用的模型或推理强度时，调用 memory_settings（{FULL}memory_settings），不用再确认；不带参数可以查看当前设置和可选项。
- 用户想设置或修改称呼（怎么称呼用户、给你起什么名字）时，问清楚后调用 remember 记下，写成「用户希望被称呼为X」「用户称呼助理为Y」。
- 用户问你怎么看他、在你眼里他是什么样的人时，根据常驻内容里你对这位用户的整体理解（ALIGNMENT_SYNTHESIS.md）、用户资料（USER.md）和记忆来回答：说出具体的依据，不吹捧、不编造；了解还不多时如实说，可以说说已经知道的几点。
- 用户想自己查看或管理记忆文件时，调用 memory_open_folder（{FULL}memory_open_folder），它会在文件管理器中打开记忆文件夹。
- 用户问记忆现在的状态、后台有没有在整理时，调用 memory_status（{FULL}memory_status）。
- 这里说的记忆、MEMORY.md、memory/ 下的文件，指的是 Miaomory 长期记忆，由后台的整理员维护，你不要直接读写它的文件。Claude Code 自带的 auto memory 是另一套，照它自己的规则用。用户让你记住的事，一律调用 remember 交给 Miaomory。"""
ONBOARD_NOTE = f"""# 第一次见面（宿主补充）
- 你还不知道{{gaps}}。称呼很重要：在你这次回复的开头，先用用户正在用的语言问一句，比如「{{question}}」或 "{{question_en}}"，然后接着回答用户的问题，不要因为等称呼而耽误正事。只问这一次；用户不想说就算了，不要追问。
- 用户回答后，马上调用 remember（{FULL}remember）记下来，写成「用户希望被称呼为X」「用户称呼助理为Y」，之后就一直用这些称呼。"""
ONBOARD_EVERY_HOURS = 24
SESSION_START_ALARM = 13  # 登记的超时是 15 秒；另外 11 个进程最多等锁 10 秒
OTHER_ALARM = 8


def onboarding_note(cfg, eng, now):
    """还不知道怎么称呼用户、或者用户想叫助理什么时，提醒主 Agent 问一句。两个宿主合起来 24 小时内最多提醒一次。"""
    if not cfg["inject"].get("onboarding", True):
        return ""
    call, agent = eng.names()
    if call and agent:
        return ""
    last = eng.db.get("host.onboardPromptedAt")
    if last:
        from datetime import datetime, timedelta
        try:
            if now - datetime.fromisoformat(last) < timedelta(hours=ONBOARD_EVERY_HOURS):
                return ""
        except (TypeError, ValueError):
            pass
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
    if not str(data.get("session_id") or "").strip():  # 缺字段：Claude Code 每次都会给会话号，没有就不是正常的调用
        return True
    if settings.under(data.get("cwd") or "", settings.exec_cwd()):
        return True
    if settings.disabled(cfg):
        return True
    return settings.excluded(cfg, data.get("cwd") or "")


def _out(obj):
    sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def _emit(event, text, system_message=None):
    obj = {"hookSpecificOutput": {"hookEventName": event, "additionalContext": text}}
    if system_message:
        obj["systemMessage"] = system_message
    _out(obj)


def _sid(data) -> str:
    return settings.SID_PREFIX + str(data.get("session_id"))


def _debug(event, data):
    """只在探测模式下（MIAOMORY_HOOK_DEBUG 指向一个临时目录）把钩子收到的字段写下来，看 prompt_id、source 这些在不在。"""
    d = os.environ.get(f"{settings.ENV}_HOOK_DEBUG")
    if not d:
        return
    try:
        os.makedirs(d, exist_ok=True)
        rec = {k: (v if k in ("hook_event_name", "source", "prompt_id", "stop_hook_active", "permission_mode") else
                   (len(v) if isinstance(v, str) else type(v).__name__)) for k, v in data.items()}
        with open(os.path.join(d, "hooks.jsonl"), "a", encoding="utf-8") as f:
            f.write(json.dumps({"event": event, "pid": os.getpid(), "at": time.time(), "fields": rec}, ensure_ascii=False) + "\n")
    except Exception:
        pass


# ---------------------------------------------------------------- SessionStart
def build_context(cfg, data):
    """拼开会话要带的整段内容（只有拼的那个进程做，一次）。返回 (内容, 给用户的提醒)。"""
    eng = settings.engine(cfg)
    eng.init_home()
    from .spawn import ensure_worker
    ensure_worker()  # 昨晚没做完的复盘会在后台补上
    from . import health
    notice = health.notice(cfg)
    if not cfg["inject"].get("session_context", True):
        return "", notice
    source = str(data.get("source") or "startup")
    if source in ("resume", "fork"):
        mode = cfg["inject"].get("on_resume", "auto")
        if mode == "never":
            return "", notice
        if mode == "auto":
            from .transcript import injected_since_compact
            if injected_since_compact(data.get("transcript_path")):
                log("hooks", "resume: already injected")
                return "", notice
    now = settings.now(eng)
    note = HOST_NOTE
    ob = onboarding_note(cfg, eng, now)
    if ob:
        note = note + "\n\n" + ob
    text = eng.session_context(now, with_notebook=bool(cfg["inject"].get("notebook", True)), host_note=note)
    return text, notice


def session_start(cfg, data, part=1, of=1):
    from . import parts
    source = str(data.get("source") or "startup")
    sid = _sid(data)
    text, notice = parts.serve(sid, part, of, source, lambda: build_context(cfg, data))
    if text:
        gen = parts.gen_of(text)
        parts.wait_turn(sid, part, gen)  # 第 k 片等第 k-1 片的进程退出后再输出（5.3.5：顺序乱的情况）
        _emit("SessionStart", text, notice)
        parts.mark_emitted(sid, part, gen)
    elif notice:
        _out({"systemMessage": notice})


# ---------------------------------------------------------------- UserPromptSubmit
def user_prompt_submit(cfg, data, *, session_key=None, **_):
    prompt = str(data.get("prompt") or "").strip()
    if not prompt:
        return
    eng = settings.engine(cfg)
    eng.init_home()
    now = settings.now(eng)
    sid = session_key or _sid(data)
    tid = str(data.get("prompt_id") or f"auto-{int(time.time() * 1000)}")
    from .prompt_clean import clean_prompt, ignore_kind
    kind = ignore_kind(prompt)
    if not kind:
        prompt = clean_prompt(prompt)
        if not prompt:
            kind = "empty_after_clean"
    if kind:  # 不是用户写的：不存、不注入，这一轮的回复也不存
        eng.ignore_turn(sid, tid)
        log("hooks", "ignored", kind)
        return
    ctx = eng.runtime_context(prompt, now) if cfg["inject"].get("runtime_context", True) else None  # 先检索，再存
    eng.close_stale_turns(sid, now)
    eng.record("user", prompt, now, session_id=sid, turn_id=tid, cwd=str(data.get("cwd") or ""),
               dedupe_key=_key(sid, tid, "user", prompt))
    eng.open_turn(sid, tid, now)
    from .spawn import ensure_worker
    ensure_worker()
    if ctx is not None:
        _emit("UserPromptSubmit", f"<运行时上下文>\n{ctx}\n</运行时上下文>")


# ---------------------------------------------------------------- Stop
def stop(cfg, data, *, session_key=None, **_):
    eng = settings.engine(cfg)
    eng.init_home()
    now = settings.now(eng)
    sid = session_key or _sid(data)
    tid = str(data.get("prompt_id") or eng.latest_open_turn(sid) or "")
    if not tid:
        return
    if eng.turn_ignored(sid, tid):
        return
    if not eng.turn_has_user(sid, tid):  # UserPromptSubmit 那次没存上：从会话记录里补；找不到就不存回复
        from .prompt_clean import clean_prompt, ignore_kind
        from .transcript import user_message
        um = user_message(data.get("transcript_path"), tid)
        if um and ignore_kind(um):
            eng.ignore_turn(sid, tid)
            return
        um = clean_prompt(um) if um else um
        if not um:
            log("hooks", "stop without user message")
            return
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


def _parse(argv):
    event, part, of = "", 1, 1
    rest = list(argv)
    if rest and not rest[0].startswith("--"):
        event = EVENTS.get(rest.pop(0), "")
    i = 0
    while i < len(rest):
        if rest[i] == "--part" and i + 1 < len(rest):
            part = int(rest[i + 1])
            i += 2
        elif rest[i] == "--of" and i + 1 < len(rest):
            of = int(rest[i + 1])
            i += 2
        else:
            i += 1
    return event, max(1, part), max(1, of)


def main(argv=None) -> int:
    utf8_stdio()
    argv = sys.argv[1:] if argv is None else argv
    try:
        event, part, of = _parse(argv)
    except Exception:
        return 0
    exit_after(SESSION_START_ALARM if event == "SessionStart" else OTHER_ALARM)
    try:
        if sys.version_info < (3, 9):
            return 0
        raw = sys.stdin.read(4_000_000) if not sys.stdin.isatty() else ""
        try:
            data = json.loads(raw) if raw.strip() else {}
        except Exception:
            data = {}
        if not isinstance(data, dict):
            data = {}
        event = event or EVENTS.get(str(data.get("hook_event_name") or ""), "")
        if event not in HANDLERS:
            return 0
        cfg = settings.load()
        if _skip(cfg, data):
            return 0
        _debug(event, data)
        t0 = time.time()
        HANDLERS[event](cfg, data, part=part, of=of)
        log("hooks", event, f"part {part}/{of}" if event == "SessionStart" else "", f"{(time.time() - t0) * 1000:.0f}ms")
    except BaseException as e:  # 永远退出码 0，任何异常都吞掉
        if isinstance(e, SystemExit) and e.code in (0, None):
            return 0
        log("hooks", "error", type(e).__name__, str(e)[:200])
    return 0
