"""本地日志：每个 1 MB 轮转，留 3 份。只写编号、数量、耗时、错误类型，不写消息正文和模型回答。"""
import os
import time

from . import settings


def log(name: str, *parts):
    try:
        d = os.path.join(settings.home(), "logs")
        os.makedirs(d, exist_ok=True)
        p = os.path.join(d, f"{name}.log")
        if os.path.exists(p) and os.path.getsize(p) > 1_000_000:
            for i in (2, 1):
                if os.path.exists(f"{p}.{i}"):
                    os.replace(f"{p}.{i}", f"{p}.{i + 1}")
            os.replace(p, f"{p}.1")
        with open(p, "a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + " ".join(str(x)[:300] for x in parts) + "\n")
    except Exception:
        pass
