"""引擎配置。

R12A 是评测里跑出 93.4% 的上线配置（work_full500/r12a.json 原样抄来，测试核对两者相同），
没写的开关取评测代码 newmem_opt.DEFAULT。这些是设计的一部分，不给用户调（docs/DESIGN.md 3.6）。

HostOptions 是宿主相关的几项（时区、v2 要求补的两个调度开关、轮次超时、记事本何时重拼、每天调用上限）。
"""
from dataclasses import dataclass, field
from typing import Optional

R12A = {
    'name': 'r12a 上线配置：上限 2 万 + 中文估算 0.65（只算正文）',
    'json_mode': True,
    'fix_fields': True,
    'book_split': True,
    'strip_marks': True,
    'syn_caps': True,
    'ctx_sentence': True,
    'answer_lang': True,
    'tail_events': True,
    'caps9': True,
    'repair_cap': True,
    'rel_recent': True,
    'night_merge': True,
    'stop_v2': False,
    'num_rule': True,
    'keep_expired': True,
    'word_match': True,
    'strip_ids': True,
    'lessons_cap': 12,
    'night_merge2': True,
    'where_free': True,
    'kw_example2': True,
    'quote_ch': True,
    'recall_trim': True,
    'book_strict': True,
    'syn_fix': True,
    'qa_rules': False,
    'qa_temp0': True,
    'qa_think': True,
    'qa_fallback': True,
    'zh_fix': True,
    'notebook': True,
    'nb_user': True,
    'nb_filter_fallback': True,
    'nb_mask': True,
    'nb_label': True,
    'nb_front': True,
    'nb_trim_msg': True,
    'notebook_cap': 20000,
    'book_drop_one': True,
    'mask_read': True,
    'nb_cjk_tok': 0.65,
}


@dataclass
class HostOptions:
    timezone: str = "system"              # 本机时区，或 "Asia/Shanghai" 这样的名字
    book_early: bool = True               # v2 5.2：一直聊个不停时，攒够一批就提前记账（设计稿）
    flush_before_nightly: bool = True     # v2 第 8 节：复盘前先把没记的账记完
    turn_open_timeout_min: int = 120      # 一轮开了这么久还没结束，按结束算（防宿主崩溃后永远挂着）
    notebook_refresh: str = "session_start"  # session_start：每个会话开头现拼；nightly：只用复盘后拼好的那份
    answer_lang_hint: bool = True         # 英文提问时注入「请用英文回答」（评测里开着）
    max_calls_per_day: int = 300          # 每天最多调多少次后台模型，到了按暂时性失败处理
    retry_minutes: tuple = (1, 5, 15, 60)  # 暂时性失败后的重试间隔，之后每 60 分钟一次
    rel_max_tries: int = 3                # 关系整理同一个实体失败几次后丢弃
    nightly_max_tries: int = 2            # 同一天的复盘失败几次后跳过
    engine_overrides: dict = field(default_factory=dict)  # 只给测试用：覆盖 R12A 里的开关


def engine_flags(opts: Optional[HostOptions] = None) -> dict:
    o = opts or HostOptions()
    flags = dict(R12A)
    flags["flush_before_nightly"] = bool(o.flush_before_nightly)
    flags.update(o.engine_overrides or {})
    return flags
