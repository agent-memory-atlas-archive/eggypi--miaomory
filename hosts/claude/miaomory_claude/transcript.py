"""Claude Code 会话记录的两个用处（docs/CLAUDE_CODE_DESIGN.md 5.3.4、5.5）：

1. Stop 时 UserPromptSubmit 那次没存上用户消息，从会话记录里补：找 type == "user"、origin.kind == "human"
   （没有 origin 的旧版本退回「message.content 是字符串」）、promptId 等于这一轮编号的最后一行。
2. 恢复会话时，看最后一个 compact_boundary 之后有没有注入过（找 ASCII 标记，不解析 JSON）。

格式不是稳定接口：整段包在异常处理里，解析不了就当没有。
"""
import json
import mmap
import os
from typing import Optional

from .parts import MARK


def _text(content) -> str:
    if isinstance(content, str):
        return content
    out = []
    for c in content or []:
        if isinstance(c, dict) and c.get("type") == "text" and isinstance(c.get("text"), str):
            out.append(c["text"])
    return "\n".join(out)


def user_message(path: Optional[str], prompt_id: Optional[str]) -> Optional[str]:
    if not path or not prompt_id:
        return None
    found = None
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            for line in f:
                if '"user"' not in line or prompt_id not in line:
                    continue
                try:
                    ev = json.loads(line)
                except Exception:
                    continue
                if ev.get("type") != "user" or ev.get("promptId") != prompt_id or ev.get("isMeta") or ev.get("isSidechain"):
                    continue
                msg = ev.get("message") or {}
                origin = ev.get("origin")
                if isinstance(origin, dict):
                    if origin.get("kind") != "human":
                        continue
                    txt = _text(msg.get("content"))
                elif isinstance(msg.get("content"), str):
                    txt = msg["content"]
                else:
                    continue
                if txt and txt.strip():
                    found = txt.strip()
    except Exception:
        return None
    return found


def injected_since_compact(path: Optional[str]) -> bool:
    """会话记录里，最后一个 compact_boundary 之后有没有本插件注入过的内容。出任何错都按「没注入过」处理。"""
    if not path:
        return False
    try:
        if os.path.getsize(path) == 0:
            return False
        with open(path, "rb") as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as mm:
            boundary = mm.rfind(b"compact_boundary")
            mark = mm.rfind(MARK.encode("ascii"))
            return mark >= 0 and mark > boundary
    except Exception:
        return False
