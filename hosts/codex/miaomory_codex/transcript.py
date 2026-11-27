"""会话记录兜底：UserPromptSubmit 那次没存上用户消息时，从 Codex 的会话记录文件里找回来（docs/DESIGN.md 6.5.5）。

官方说这个文件的格式「不是稳定接口」，所以三种已知写法都认，整段包在异常处理里，解析不了就当没有。
"""
import json
from typing import Optional


def _text(content) -> str:
    if isinstance(content, str):
        return content
    out = []
    for c in content or []:
        if isinstance(c, dict) and c.get("type") in ("input_text", "text") and isinstance(c.get("text"), str):
            if not c["text"].lstrip().startswith("<"):  # 跳过 <environment_context> 这类系统附加块
                out.append(c["text"])
    return "\n".join(out)


def user_message(path: Optional[str], turn_id: Optional[str]) -> Optional[str]:
    if not path:
        return None
    found, last = None, None
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            for line in f:
                try:
                    ev = json.loads(line)
                except Exception:
                    continue
                p = ev.get("payload") or {}
                txt, tid = None, p.get("turn_id")
                if ev.get("type") == "event_msg" and p.get("type") == "item_completed" and (p.get("item") or {}).get("type") == "UserMessage":
                    it = p["item"]
                    txt = it.get("text") or _text(it.get("content"))
                elif ev.get("type") == "event_msg" and p.get("type") == "user_message":
                    txt = p.get("message")
                elif ev.get("type") == "response_item" and p.get("type") == "message" and p.get("role") == "user":
                    txt = _text(p.get("content"))
                if txt and txt.strip():
                    last = txt.strip()
                    if turn_id and tid == turn_id:
                        found = last
    except Exception:
        return None
    return found or (last if not turn_id else found or last)
