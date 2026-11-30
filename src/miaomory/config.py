"""引擎配置。

R12A 是评测里跑出 93.4% 的上线配置（work_full500/r12a.json 原样抄来，测试核对两者相同），
没写的开关取评测代码 newmem_opt.DEFAULT。这些是设计的一部分，不给用户调（docs/DESIGN.md 3.6）。

HostOptions 是宿主相关的几项（时区、v2 要求补的两个调度开关、轮次超时、记事本何时重拼、每天调用上限）。

DEEPEN 是「理解逐步加深」（docs/plans/deepen-understanding.md，逻辑在 deepen.py）的阈值，只在 HostOptions.deepen 打开时
并进引擎开关；关着时引擎开关和以前逐字相同。照 3.6 的惯例，也不给用户调。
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


DEEPEN = {
    "deep_events": 6000,          # 当晚流水事件行上限（字），按小节均匀取
    "deep_claims": 2500,          # 当晚记忆条目上限（字），超了按重要度取
    "deep_list_chars": 2500,      # 材料里的理解清单上限（字）
    "deep_list_cut": 60,          # 材料里初步条目的文字截到多长（中文按字，英文按两倍字符），同样额度多放一些
    "deep_weekly_list_chars": 8000,  # 周整理材料里的清单上限（字）：要看全清单才合并得了
    "deep_early_weekly": True,    # 还没有身份一句时提前做周整理
    "deep_early_weekly_after": 3,  # ……第几晚起
    "deep_early_weekly_max": 2,   # ……最多提前几次
    "deep_promote_days": 3,       # 几个不同的日子有依据才转正
    "deep_max_ops": 12,           # 每晚最多几个操作
    "deep_max_add": 2,            # 每节每晚最多新增几条（推断）
    "deep_max_pin": 2,            # 每节每晚最多置顶几条原话（单独算，不占上面的名额）
    "deep_max_focus": 5,          # 每晚最多几条「在忙」
    "deep_sim_dup": 0.6,          # 新增和已有条目重合到这么多，改为确认
    "deep_sim_revise": 0.5,       # 微调、周整理合并原话条目时，新旧文字至少重合这么多
    "deep_sim_reword": 0.3,       # 周整理改写推断条目时，新旧文字至少重合这么多
    "deep_quote_precision": 0.6,  # 只做影子统计（supports）：解读的实词至少六成出自用户原话
    "deep_quote_coverage": 0.2,   # 只做影子统计（supports）：原话的实词至少两成出现在解读里
    "deep_revise_gap": 7,         # 稳定条目两次微调至少隔几天
    "deep_ttl_focus": 7,          # 在忙、眼下可做：多少天没出现过期
    "deep_ttl_friction": 14,      # 摩擦：多少天过期
    "deep_ttl_theme": 45,         # 长期在做的主题：多少天没出现转休眠
    "deep_dormant": 90,           # 推断条目：多少天没再确认转休眠
    "deep_dormant_active": 20,    # ……且其后至少有这么多个活跃日
    "deep_active_days": 3,        # 其余过期条件要求其后至少有这么多个活跃日
    "deep_legacy_ttl": 14,        # 迁移导入的旧条目：多少天没被确认转休眠（boundaries 除外）
    "deep_theme_days": 3,         # 在忙的事在窗口里出现几天晋升为主题
    "deep_theme_window": 14,      # ……窗口多少天
    "deep_dream_keep": 14,        # 往期复盘留几篇
    "deep_weekly_every": 7,       # 每几次复盘做一次周整理
    "deep_weekly_chars": 11000,   # 周整理材料上限（字，含清单）
    "deep_rebuild_days": 90,      # 补建看最近多少天
    "deep_rebuild_chunk": 14,     # 每批多少天
    "deep_rebuild_max_calls": 8,  # 补建最多几次调用
    "deep_rebuild_chars": 24000,  # 每批材料上限（字）
    "deep_caps": {"who": 500, "value": 400, "boundaries": 450, "frictions": 300, "strengthen": 350, "where": 300},
    "deep_total": 2500,           # 渲染后的整份 ALIGNMENT_SYNTHESIS.md 上限（和常驻上限相同）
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
    deepen: bool = False                  # 理解逐步加深：复盘改成维护理解清单、注入文件由程序生成（默认关）
    deepen_weekly: bool = True            # 开着 deepen 时，每 7 次复盘做一次周整理
    engine_overrides: dict = field(default_factory=dict)  # 只给测试用：覆盖 R12A 里的开关


def engine_flags(opts: Optional[HostOptions] = None) -> dict:
    o = opts or HostOptions()
    flags = dict(R12A)
    flags["flush_before_nightly"] = bool(o.flush_before_nightly)
    if o.deepen:  # 关着时一个键都不加，和以前逐字相同
        flags["deepen"] = True
        flags.update(DEEPEN)
        flags["deep_weekly"] = bool(o.deepen_weekly)
    flags.update(o.engine_overrides or {})
    return flags
