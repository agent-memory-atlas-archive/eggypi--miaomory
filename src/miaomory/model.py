"""后台模型接口。引擎调模型只经过这里（docs/DESIGN.md 6.2）。

宿主实现一个有 complete(system, user, *, task) -> str 方法的对象：发一次请求，返回模型的最后一条回答原文。
解析 JSON、三次重试由引擎做（core/llm.py，照评测代码），宿主不用管。

失败要分两类抛出：
- ModelTransientError：断网、超时、限流、额度用完、没登录、找不到程序、到了每天上限。引擎什么都不写，稍后重试。
- ModelContentError：内容被挡、模型拒绝、回答不是 JSON、结构不对。引擎按设计走拆半、跳过等路径。
"""
from typing import Callable, List, Optional, Tuple, Union

TRANSIENT_KINDS = ("network", "timeout", "rate_limit", "quota", "auth", "unavailable", "daily_cap")
CONTENT_KINDS = ("filter", "refusal", "json", "unsupported")


class ModelTransientError(BaseException):
    """继承 BaseException：评测代码里到处是 except Exception，暂时性失败必须穿过它们，一直冒到调度层。"""

    def __init__(self, kind="unavailable", detail=""):
        super().__init__(f"{kind}: {detail}" if detail else kind)
        self.kind = kind
        self.detail = detail


class ModelContentError(RuntimeError):
    def __init__(self, kind="filter", detail=""):
        super().__init__(f"{kind}: {detail}" if detail else kind)
        self.kind = kind
        self.detail = detail


class FakeModel:
    """测试用。script(task, system, user) 返回字符串、dict，或者一个异常实例（会被抛出）。"""

    name = "fake"

    def __init__(self, script: Callable[[str, str, str], Union[str, dict, BaseException]]):
        self.script = script
        self.calls: List[Tuple[str, str, str]] = []

    def complete(self, system: str, user: str, *, task: str) -> str:
        self.calls.append((task, system, user))
        out = self.script(task, system, user)
        if isinstance(out, BaseException):
            raise out
        if isinstance(out, (dict, list)):
            import json
            return json.dumps(out, ensure_ascii=False)
        return out


def drop_nulls(v):
    """严格 schema 下模型会把没有内容的字段交回成 null；删掉它们，后面的代码看到的就和「省略」一样。"""
    if isinstance(v, dict):
        return {k: drop_nulls(x) for k, x in v.items() if x is not None}
    if isinstance(v, list):
        return [drop_nulls(x) for x in v]
    return v
