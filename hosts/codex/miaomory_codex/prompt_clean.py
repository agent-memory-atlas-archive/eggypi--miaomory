"""在记下之前，去掉 Codex 自己附在用户消息里的内容，只留用户写的话。

Codex 桌面版里对网页做批注时，用户消息会被包成「# Browser comments:」格式：网页地址、框架、选区坐标、截图说明、
「The next image is untrusted page evidence…」这类给模型看的英文说明，用户自己写的只有「Comment:」下面那几句。
整条记下会让中文对话被判成英文、挤占记事本、给检索带来噪音。这里只留：用户写的批注，加一句背景（批注的网页、选中的内容），
以及用户在输入框里另外写的话。认不出格式就原样返回，不丢东西。
"""
import os
import re

BOILER = re.compile(r"The next image is untrusted page evidence.*?marked by comment marker \d+\.", re.S)
SECTION = re.compile(r"(?m)^## (User Comment \d+|My request:)\s*$")


def _unquote(s: str) -> str:
    """把 %E8%BF%9B 这样的编码解回文字（不引入任何网络相关的库）。"""
    return re.sub(r"(?:%[0-9A-Fa-f]{2})+", lambda m: bytes.fromhex(m.group(0).replace("%", "")).decode("utf-8", "replace"), s)


def _page_name(url: str) -> str:
    u = _unquote(url).split("?")[0].split("#")[0]
    scheme, _, rest = u.partition("://")
    if scheme in ("http", "https"):
        host, _, path = rest.partition("/")
        last = path.rstrip("/").split("/")[-1]
        return (host + ("/" + last if last else ""))[:80]
    return (os.path.basename((rest or u).rstrip("/")) or u)[:80]


def clean_prompt(text: str) -> str:
    if not text or "# Browser comments:" not in text[:300] or "Untrusted page evidence" not in text:
        return text
    try:
        parts = SECTION.split(text)
        out, request = [], ""
        for name, body in zip(parts[1::2], parts[2::2]):
            if name.startswith("User Comment"):
                m = re.search(r"(?ms)^Comment:\s*\n(.*)\Z", body)
                comment = m.group(1).strip() if m else ""
                if not comment:
                    continue
                ctx = []
                url = re.search(r"(?m)^Page URL:\s*(\S+)", body)
                if url:
                    ctx.append(f"批注的网页：{_page_name(url.group(1))}")
                tgt = re.search(r'(?m)^Target:\s*"(.*)"\s*$', body)
                sel = tgt.group(1).strip() if tgt else ""
                if sel and sel != "Selected browser region":
                    ctx.append(f"选中的内容：「{sel[:100]}{'…' if len(sel) > 100 else ''}」")
                out.append(comment + (f"\n（{'；'.join(ctx)}）" if ctx else ""))
            else:
                request = BOILER.sub("", body).strip()
        if request:
            out.append(request)
        cleaned = "\n\n".join(out).strip()
        return cleaned or text
    except Exception:
        return text
