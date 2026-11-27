"""评测代码调模型的入口（llm.chat_json）的替身。

评测里的 llm.chat_json：最多三次；前两次原样重发，第三次把上一次的坏输出交回去要求改成合法 JSON；
三次都不行抛 RuntimeError。这里逐条照搬，只是把「发一次请求」换成宿主提供的 BackgroundModel.complete，
它是单轮的，所以第三次把坏输出和那句要求接在材料后面。

两类失败（docs/DESIGN.md 4.7）：
- ModelContentError（内容被挡、拒绝、结构不对）是普通异常，评测代码里的 except Exception 照常接住，
  走它原有的拆半、跳过等路径。
- ModelTransientError（断网、限流、额度……）继承 BaseException，会穿过评测代码的 except Exception，
  一直冒到调度层，由调度层停下、什么都不写、稍后重试。只有按需对账和索引卡整理例外：它们是记账成功之后的
  附带小步骤，评测代码对它们的失败本来就是「放弃这一次」，所以这里把暂时性失败转成普通异常交给它们。
"""
import json
import re
import threading

from ..model import ModelContentError, ModelTransientError

_state = threading.local()
FAILURES = {}          # tag -> 内容原因失败的次数（调度层用它判断复盘、关系整理这一次有没有成功）
CALLS = {}             # tag -> 调用次数
SOFT_TAGS = ("reconcile", "tidy")
RETRY_NOTE = "上面的输出不是合法 JSON（{e}）。请原样重新输出，只输出合法 JSON：字符串里的双引号要转义成 \\\"，不要有多余的文字。"


def bind(model, before_call=None):
    """把这个线程里的模型调用转给 model。before_call(tag) 在每次真正发请求前调用（每天上限在这里查）。"""
    _state.model = model
    _state.before = before_call


def bound():
    return getattr(_state, "model", None)


def _complete(system, user, tag):
    model = bound()
    if model is None:
        raise ModelTransientError("unavailable", "没有配置后台模型")
    before = getattr(_state, "before", None)
    if before:
        before(tag)
    CALLS[tag] = CALLS.get(tag, 0) + 1
    out = model.complete(system, user, task=tag or "other")
    if isinstance(out, (dict, list)):
        out = json.dumps(out, ensure_ascii=False)
    return out or ""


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
    """和评测里的 llm.chat_json 同样的三次。max_tokens、json_mode 在宿主模型里没有对应的设置，忽略。"""
    try:
        return _chat_json(system, user, tag)
    except ModelTransientError as e:
        if tag in SOFT_TAGS:
            FAILURES[tag] = FAILURES.get(tag, 0) + 1
            raise RuntimeError(f"暂时性失败，这一次跳过：{e}")
        raise
    except Exception:
        FAILURES[tag] = FAILURES.get(tag, 0) + 1
        raise


def _chat_json(system, user, tag):
    material = user
    last = None
    for attempt in range(3):
        content = _complete(system, material, tag)
        try:
            return extract_json(content)
        except Exception as e:
            last = e
            if attempt == 1:  # 第三次：把坏输出给它，要求改成合法 JSON
                material = user + "\n\n上一次的输出：\n" + content[:20000] + "\n\n" + RETRY_NOTE.format(e=e)
    raise ModelContentError("json", f"三次都没拿到 JSON：{last}")


def chat(*a, **k):  # 评测里的问答循环用它；插件不在作答循环里
    raise ModelContentError("unsupported", "宿主自己作答，引擎不提供 chat()")
