"""在记下之前，认出不是用户写的消息、去掉夹在用户消息里的系统标签（docs/CLAUDE_CODE_DESIGN.md 5.4）。

只剔除不是用户写的东西，记忆规则不变。认不出的原样记。
"""
import re
from typing import Optional

# 整条开头是这些：不是用户写的，整轮不记
IGNORE_PREFIX = (
    ("<task-notification", "task_notification"),
    ("<local-command-stdout", "local_command"),
    ("<local-command-caveat", "local_command"),
    ("<teammate-message", "teammate"),
    ("<peer-message", "peer"),
    ("<agent-message", "agent"),               # 子代理、同一会话里别的代理交回来的报告（2026-11-23 实测）
    ("<side-sessions-event", "side_session"),  # 桌面版：别的会话结束一轮时发来的事件
    ("<ci-monitor-event", "ci_monitor"),       # 桌面版：盯着的 PR 有动静
    ("<channel ", "channel"),
    ("[SYSTEM NOTIFICATION", "system_notification"),  # 桌面版：后台任务完成的通知
)
NOT_USER = ("NOT USER INPUT", "not a message from the user", "NOT a message from the user")
COMMAND_MARK = "[Miaomory 快捷指令]"
PAIRED = re.compile(r"<system-reminder\b[^>]*>.*?</system-reminder>", re.S)
SELF_CLOSING = re.compile(r"<artifact-content-authored-by-others\s*/>")


def ignore_kind(text: str) -> Optional[str]:
    """不是用户写的，返回类型名（只进日志）；是用户写的返回 None。"""
    t = (text or "").lstrip()
    for prefix, kind in IGNORE_PREFIX:
        if t.startswith(prefix):
            return kind
    head = t[:200]
    if t.startswith("/miaomory:") or COMMAND_MARK in head or "<command-name>/miaomory:" in head:
        return "miaomory_command"
    if t.startswith("[") and any(x in t[:300] for x in NOT_USER):  # 宿主写明了「不是用户写的」
        return "system_notification"
    if t.startswith("<system-reminder") and not clean_prompt(t):
        return "system_reminder"
    return None


# 桌面版把网页（artifact）上的评论转给 Claude 时，外面包着两千多字的英文转发说明和安全提示，
# 用户写的只有 BEGIN/END 之间以「> 」开头的那几行（2026-11-24 实测）。整条记下会让记事本压长消息时
# 正好丢掉中间的评论、只剩外壳，还让运行时上下文误判成英文提问。这里只留评论，加一句背景。
ARTIFACT_HEAD = "[Artifact comment sent to Claude]"
ARTIFACT_BLOCK = re.compile(r"=== BEGIN ARTIFACT COMMENT (\w+) ===\n(.*?)\n=== END ARTIFACT COMMENT \1 ===", re.S)


def artifact_comment(text: str) -> Optional[str]:
    """认出桌面版转来的网页评论，返回「评论原文 +（位置、选中的内容）」；认不出返回 None。"""
    t = (text or "").lstrip()
    if not t.startswith(ARTIFACT_HEAD):
        return None
    blocks = list(ARTIFACT_BLOCK.finditer(t))
    comments = []
    for m in blocks:
        body = "\n".join(re.sub(r"^> ?", "", l) for l in m.group(2).split("\n")).strip()
        if body:
            comments.append(body)
    if not comments:
        return None
    rest = t[blocks[-1].end():]
    ctx = []
    loc = re.search(r"(?m)^Location:\s*(.+?)\s*$", rest)
    sel = re.search(r"(?m)^Selected text:\s*(.+?)\s*$", rest)
    if loc:
        ctx.append(f"位置：{loc.group(1)[:80]}")
    if sel:
        s = sel.group(1)
        ctx.append(f"选中的内容：「{s[:100]}{'…' if len(s) > 100 else ''}」")
    return "\n\n".join(comments) + "\n（对网页的评论" + ("；" + "；".join(ctx) if ctx else "") + "）"


def clean_prompt(text: str) -> str:
    """网页评论只留评论本身；去掉成对的 <system-reminder>…</system-reminder> 和 <artifact-content-authored-by-others/>，其余照记。"""
    try:
        ac = artifact_comment(text)
        if ac:
            return ac
    except Exception:
        pass
    if not text or ("<system-reminder" not in text and "<artifact-content-authored-by-others" not in text):
        return text
    try:
        out = SELF_CLOSING.sub("", PAIRED.sub("", text))
        return re.sub(r"\n{3,}", "\n\n", out).strip()
    except Exception:
        return text
