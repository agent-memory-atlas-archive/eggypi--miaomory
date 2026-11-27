"""GLM 调用：OpenAI 兼容接口，关闭思考，带重试、退避和用量统计。

凭证从环境变量读：LME_ENV_FILE 指向一个 .env（含 MODEL_BASE_URL / MODEL_API_KEY），
模型名用 LME_MODEL（默认 glm-5.3）。密钥不打印、不落盘。
"""
import json
import os
import random
import re
import threading
import time
import urllib.error
import urllib.request

_lock = threading.Lock()
USAGE = {"calls": 0, "prompt": 0, "completion": 0, "errors": 0, "retries": 0}
_cfg = {}
_sem = None
_tl = threading.local()


def local_usage(reset=False):
    """当前线程（= 当前这道题）累计的用量。"""
    if reset or not hasattr(_tl, "u"):
        _tl.u = {"calls": 0, "prompt": 0, "completion": 0, "by_tag": {}, "max_in": {}}
    return _tl.u


def _load():
    if _cfg:
        return _cfg
    env = os.environ.get("LME_ENV_FILE", "")
    vals = {}
    if env and os.path.exists(env):
        for line in open(env, encoding="utf-8"):
            m = re.match(r"^\s*([A-Z_]+)\s*=\s*(.*)\s*$", line)
            if m:
                vals[m.group(1)] = m.group(2).strip().strip('"').strip("'")
    _cfg["base"] = os.environ.get("MODEL_BASE_URL") or vals.get("MODEL_BASE_URL", "")
    _cfg["key"] = os.environ.get("MODEL_API_KEY") or vals.get("MODEL_API_KEY", "")
    _cfg["model"] = os.environ.get("LME_MODEL", "glm-5.3")
    if not _cfg["base"] or not _cfg["key"]:
        raise RuntimeError("缺少 MODEL_BASE_URL / MODEL_API_KEY（设置 LME_ENV_FILE）")
    return _cfg


class Limiter:
    """自适应并发：被限流（429/1302）就降一档，连续成功就升一档。"""

    def __init__(self, start, hi, lo=2):
        self.cur, self.hi, self.lo = start, hi, lo
        self.active = 0
        self.ok_streak = 0
        self.cv = threading.Condition()

    def acquire(self):
        with self.cv:
            while self.active >= int(self.cur):
                self.cv.wait()
            self.active += 1

    def release(self):
        with self.cv:
            self.active -= 1
            self.cv.notify_all()

    def throttled(self):
        with self.cv:
            self.cur = max(self.lo, self.cur - 1)
            self.ok_streak = 0

    def success(self):
        with self.cv:
            self.ok_streak += 1
            if self.ok_streak >= 25 and self.cur < self.hi:
                self.cur += 1
                self.ok_streak = 0
                self.cv.notify_all()


def set_concurrency(n, start=None):
    global _sem
    _sem = Limiter(start or n, n)


def chat(messages, max_tokens=4000, tools=None, temperature=None, timeout=300, tag="", response_format=None, thinking=False):
    """返回 assistant message（dict）。网络错误、429、5xx 退避重试。thinking=True 时开思考（第 6 轮问答用）。"""
    cfg = _load()
    # 2026-11-22：后台整理记忆可以换成另一个模型（LME_CLERK_MODEL，比如 glm-5.3-flash）；
    # 回答（qa）和判分（judge）仍用 LME_MODEL。不设这个变量时行为和以前完全一样。
    model = cfg["model"]
    if os.environ.get("LME_CLERK_MODEL") and tag not in ("qa", "judge"):
        model = os.environ["LME_CLERK_MODEL"]
    body = {"model": model, "messages": messages, "max_tokens": max_tokens,
            "stream": False, "thinking": {"type": "enabled" if thinking else "disabled"}}
    if temperature is not None:
        body["temperature"] = temperature
    if tools:
        body["tools"] = tools
    if response_format:
        body["response_format"] = response_format
    data = json.dumps(body, ensure_ascii=False).encode("utf-8")
    delay = 5.0
    for attempt in range(60):
        req = urllib.request.Request(cfg["base"].rstrip("/") + "/chat/completions", data=data, method="POST",
                                     headers={"Content-Type": "application/json", "Authorization": "Bearer " + cfg["key"]})
        try:
            if _sem:
                _sem.acquire()
            try:
                with urllib.request.urlopen(req, timeout=timeout) as r:
                    out = json.loads(r.read().decode("utf-8"))
            finally:
                if _sem:
                    _sem.release()
            msg = out["choices"][0]["message"]
            msg["_finish"] = out["choices"][0].get("finish_reason")  # 第 7 轮兜底用：length 表示被输出上限截断
            if _sem:
                _sem.success()
            u = out.get("usage") or {}
            pt, ct = int(u.get("prompt_tokens") or 0), int(u.get("completion_tokens") or 0)
            rt = int(((u.get("completion_tokens_details") or {}).get("reasoning_tokens")) or 0)
            with _lock:
                USAGE["calls"] += 1
                USAGE["prompt"] += pt
                USAGE["completion"] += ct
            lu = local_usage()
            lu["calls"] += 1
            lu["prompt"] += pt
            lu["completion"] += ct
            t = lu["by_tag"].setdefault(tag or "other", [0, 0, 0])
            t[0] += 1
            t[1] += pt
            t[2] += ct
            if rt:
                lu.setdefault("reasoning", {}).setdefault(tag or "other", 0)
                lu["reasoning"][tag or "other"] += rt
            mx = lu.setdefault("max_in", {})
            mx[tag or "other"] = max(mx.get(tag or "other", 0), pt)
            lu.setdefault("models", {})[tag or "other"] = out.get("model") or model  # 每个环节实际用的模型，事后可查
            return msg
        except urllib.error.HTTPError as e:
            code = e.code
            try:
                detail = e.read().decode("utf-8")[:300]
            except Exception:
                detail = ""
            if code == 400 and "thinking" in body and "thinking" in detail.lower():
                body.pop("thinking", None)
                data = json.dumps(body, ensure_ascii=False).encode("utf-8")
                continue
            if code == 429 or "1302" in detail or "1305" in detail:
                with _lock:
                    USAGE["retries"] += 1
                    USAGE["throttled"] = USAGE.get("throttled", 0) + 1
                if _sem:
                    _sem.throttled()
                time.sleep(3 + random.random() * 4)
                continue
            if code in (500, 502, 503, 504, 529):
                with _lock:
                    USAGE["retries"] += 1
                time.sleep(delay + random.random() * 3)
                delay = min(delay * 1.8, 120)
                continue
            with _lock:
                USAGE["errors"] += 1
            raise RuntimeError(f"HTTP {code}: {detail}")
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError, json.JSONDecodeError, KeyError) as e:
            with _lock:
                USAGE["retries"] += 1
            time.sleep(delay + random.random() * 3)
            delay = min(delay * 1.8, 180)
            continue
    with _lock:
        USAGE["errors"] += 1
    raise RuntimeError("重试多次仍失败")


def extract_json(text):
    text = (text or "").strip()
    m = re.search(r"```(?:json)?\s*([\s\S]*?)```", text)
    if m:
        text = m.group(1).strip()
    try:
        return json.loads(text)
    except Exception:
        pass
    s, e = text.find("{"), text.rfind("}")
    if s >= 0 and e > s:
        try:
            return json.loads(text[s:e + 1])
        except Exception:
            pass
        try:  # 后面跟了多余的内容：只取第一个完整的对象
            return json.JSONDecoder().raw_decode(text[s:])[0]
        except Exception:
            pass
    raise ValueError("不是 JSON")


def chat_json(system, user, max_tokens=8000, tag="", json_mode=False):
    msgs = [{"role": "system", "content": system}, {"role": "user", "content": user}]
    last = None
    for attempt in range(3):
        msg = chat(msgs, max_tokens=max_tokens, tag=tag, temperature=0.2,
                   response_format={"type": "json_object"} if json_mode else None)
        content = msg.get("content") or ""
        try:
            return extract_json(content)
        except Exception as e:
            last = e
            if attempt == 1:  # 第三次：把坏输出给它，要求改成合法 JSON
                msgs = msgs + [{"role": "assistant", "content": content[:20000]},
                               {"role": "user", "content": f"上面的输出不是合法 JSON（{e}）。请原样重新输出，只输出合法 JSON：字符串里的双引号要转义成 \\\"，不要有多余的文字。"}]
    raise RuntimeError(f"三次都没拿到 JSON：{last}")
