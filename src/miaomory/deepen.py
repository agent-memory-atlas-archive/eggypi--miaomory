"""理解逐步加深（docs/plans/deepen-understanding.md）。开关 HostOptions.deepen，默认关；关着时这个模块一行都不跑。

整体理解从六段自由文字，改成一份带编号、带依据、带日期的「理解清单」（dreams/alignment/UNDERSTANDING.json）：
- 模型每晚只能提交小操作（确认、新增、微调、改口、了结，外加「在忙」），依据只填材料里的编号（c1、e1…）。
- 程序校验依据、数天数、转正、过期，再由程序生成注入的 ALIGNMENT_SYNTHESIS.md（路径和六个 ## 标题不变）。
- 用户亲口说的（原话）：模型挑出值得置顶的那句（pin），程序核对它确实是用户私聊里逐字说过的，条目文字就用原话本身；
  只能被确认或被用户自己改口。用户手改 ALIGNMENT_SYNTHESIS.md 也算数。
- 失败等于不变：JSON 坏了、依据对不上、整次调用失败，清单和注入文件都原样不动。

这里只依赖 OptMemory 已有的接口（read、write、parse_entries、note_rel、note_days、messages、kv、now、stats、C、
user_name、lang_line、prune_repairs、pages_in、path），模型调用走 self._deep_cj。评测侧可以写
class Replay(DeepenMixin, OptMemory)，记账和问答用同一套代码，只换复盘。
"""
import copy
import hashlib
import json
import os
import re
from datetime import datetime, timedelta

from .config import DEEPEN
from .core import llm
from .core.newmem import EN_STOP, LANG_RULE, T, norm, one_line, quote_ok, section, set_section
from .core.newmem_opt import (CJK_RX, CN_STOP, EXTRA_STOP, RETAINED, WEEK_CN, OptMemory, cj, cjk_ratio, cut_sentence,
                              looks_secret, mask_secrets)
from .model import ModelTransientError

UNDERSTANDING = "dreams/alignment/UNDERSTANDING.json"
SYNTH = "dreams/alignment/ALIGNMENT_SYNTHESIS.md"
LEGACY = "dreams/alignment/ALIGNMENT_SYNTHESIS.legacy.md"
CORRUPT = "dreams/alignment/UNDERSTANDING.corrupt.json"
LEGACY_RX = re.compile(r"^ALIGNMENT_SYNTHESIS\.legacy(?:-\d{4}-\d{2}-\d{2})?\.md$")  # 首次迁移的备份，和开关关过之后的带日期备份
REPAIR = "dreams/alignment/REPAIR_THREADS.yaml"
TITLES = dict(OptMemory.SYN)
SECS = ("who", "value", "boundaries", "frictions", "strengthen")      # 模型每晚能新增的小节
REBUILD_SECS = ("who", "value", "boundaries", "strengthen")           # 补建能新增的小节
LONG = ("who", "value", "boundaries", "strengthen")                    # 长期层
PREFIX = {"who": "w", "value": "v", "boundaries": "b", "frictions": "f", "strengthen": "s", "theme": "t", "focus": "k"}
LAYER = {"who": "long", "value": "long", "boundaries": "long", "strengthen": "long", "theme": "weeks", "frictions": "weeks",
         "focus": "days"}
SEC_ALIAS = {"values": "value", "boundary": "boundaries", "rules": "boundaries", "rule": "boundaries", "friction": "frictions",
             "strength": "strengthen", "strengthens": "strengthen", "identity": "who", "person": "who"}
SHOWN = ("candidate", "stable")
IN_USE = ("candidate", "stable", "suspended")
SAL = {"high": 0, "medium": 1, "low": 2}
EXPLICIT_KINDS = ("preference", "correction")
SIM_STOP = set(EN_STOP) | set(EXTRA_STOP) | {"user", "users", "user's", "assistant", "please"}
# 中文两字的虚词、套话：共有它们不说明说的是同一件事（「可以」「今天」「希望」……）
FUNC_BIGRAMS = set("""可以 我们 一下 这个 那个 就是 还是 已经 没有 什么 怎么 因为 所以 但是 如果 时候 现在 今天 明天 昨天
一个 一些 这样 那样 这些 那些 他们 你们 觉得 知道 需要 应该 可能 然后 还有 其实 比较 非常 特别 而且 或者 以后 之前 之后
一直 一起 东西 问题 希望 不能 不要 不用 不过 不管 无论 每次 有点 一点 今晚 最近 这次 那次 刚才 一样 不是 是不 一定 记住
用户 助理 自己 大家 其他 别的 别人 之类 等等 怎样 如何 为什么 能不 要不 尽可 尽量 务必 一定""".split())
NEG_ZH = re.compile(r"不|没|别|无|勿|非|未")
NOT_NEG = set("不同 不断 不少 不仅 不久 不过 不管 不错 没错 非常 无论 无数 无限 未来 别人 别的 特别 区别 分别 差别 告别 级别 类别 性别".split())
NEG_EN = re.compile(r"\b(?:not|no|never|none|nobody|nothing|neither|nor|without|cannot)\b|n't\b", re.I)
CLAUSE_RX = re.compile(r"[，。！？；、：,.!?;:\n]")
NEG_VERB_RX = re.compile(r"防止|避免|禁止|杜绝|严禁|不准|免得|以免|\b(?:avoid|prevent|forbid|stop)\w*", re.I)  # 意思上的否定：「防止 X」就是「不能 X」
POLAR_RX = re.compile(r"[，。！？；、：,.!?;:\n]|(?<!不)但是?|可是|不过|然而|\bbut\b", re.I)
STOP_CH = set(CN_STOP) | set("与及或")  # 连词和「和」一样不算实词：「群与群」「A 及 B」拆出的两字不说明说的是同一件事
FRICTION_DATE_RX = re.compile(r"^\s*(?:(?:\d{4}\s*[-/.年]\s*)?\d{1,2}\s*[-/.月]\s*\d{1,2}\s*[日号]?\s+)*(?:\d{4}\s*[-/.年]\s*)?\d{1,2}\s*[-/.月]\s*\d{1,2}\s*[日号]?\s*[：:，,]\s*")  # 开头的「11-25：」「11-28 2026-11-28：」
SUBJ_RX = re.compile(r"用户|助理|\bthe user'?s?\b|\bassistant\b", re.I)
DATE_RX = re.compile(r"\d{4,}|(?<!\d)\d{1,2}\s*[-/.]\s*\d{1,2}(?!\d)|\d+\s*[年月日号]|"
                     r"\b(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?\s+\d{1,2}\b", re.I)
IDS_RX = re.compile(r"\s*[（(]\s*(m\d+(?:\s*[,，、]\s*m\d+)*)\s*[)）]\s*$")
TIME_RX = re.compile(r"^(\d{1,2}:\d{2})\s*")
NULLISH = {"", "null", "none", "无", "（无）", "n/a", "-", "—"}

# ==================================================================== 三段提示词（4.1–4.3）
NIGHT_DEEP = """你为一位助理写今晚的复盘，并维护它对这位用户的「理解清单」。只输出 JSON。

理解清单是一条条带编号的观察，靠日积月累变准。你今晚只能做小改动，不能重写。
顺序：先写 dream，再写 ops，再写 focus。

"dream"：以助理的第一人称写三段，共 300 字以内——今天用户主要在忙什么；我哪里帮到了、哪里没做好；明天第一步。先看前一晚的复盘：它写的「明天第一步」今天做了没有。不编造，不吹捧，不说教。
"day_line"：一句话写今天的主题，40 字以内。

"ops"：对理解清单的修改，最多 8 条；今天的材料里没有依据就给空数组。每条都要在 "ev" 里写依据的编号（今天材料里 c 开头的条目、e 开头的事件行），没有依据的修改会被丢弃。用不到的字段给 null。
- confirm：清单里已有的一条，今天又看到了依据。意思相近就用 confirm，不要另加一条。给 id 和 ev。id 必须是理解清单里的编号（w、v、b、f、s、t、k 开头），不是 c、e 开头的依据编号；清单还是空的时只用 add。
- add：清单里没有的新观察。给 sec、text（一句话）、ev、pin。sec 只能是：who（他是怎样的人、该怎么为他做事）、value（他看重什么）、boundaries（他明确定下的规矩）、frictions（我做错、惹他不满的事。text 里不要带日期，日期由程序标）、strengthen（我以后怎样做能更好地帮到他）。
- revise：把已有的一条说得更准。只能微调，意思不能换。给 id、text、ev。
- replace：用户今天明确改了口，原来那条不再成立。给 id、text、ev，依据必须是 c 开头的条目。要改掉标着「原话」的条目，必须填 pin。
- resolve：这条摩擦今天看已经解决。给 id、ev。
规则：
- who 和 value 写的是为人和做事的方式，要能管很久。只在今天成立的事（今天在改哪篇文章、在测哪个功能）不要放进去，放到 focus。
- boundaries 只收用户明确说出的规矩，依据必须是 c 开头的条目。
- pin（置顶原话）：只用于 value 和 boundaries，别的情况给 null。今天的记忆条目里标着「可置顶」的，是用户在私聊里亲口说的话。其中他为自己定下的、换一个项目或过一个月仍然适用的规矩或原则，在 pin 里填那条的 c 编号：程序会把他的原话原样作为条目文字，text 写你的一句解读。只管某一段、某一次、某个文件的要求（「这段改短一点」「按第一版的文字来」），他给自己在做的产品、项目定的设计要求（「这个页面别显示编号」），都不算规矩，不要置顶。拿不准就不填。清单里已有的推断今天被他亲口说了，也可以 confirm 加 pin，升为原话。
- 标着「原话」的条目是用户亲口说的，文字不能改，只能 confirm 或 replace。
- 只写解读，不写具体的数字、日期和设定。

"focus"：今天的材料里出现过的、用户在忙的事和还没了结的事，最多 5 条，重要的在前。每条：id（清单「近期在忙」里今天仍在继续的，填原编号；新的给 null）、text（一句话，写清是哪件事、现在到哪一步）、ev、help（我可以主动做的下一步，没有就给 null）。清单里今天没提到的在忙事项不要写，程序会留着它。
"recent"：一两句话写用户的近况，120 字以内，不写身份，不写偏好；和现有的一样就给 null。
"rupture_turns"：今天用户纠正助理或表达不满的轮数（整数）。"repaired"：现有修复线程里今晚看已经修复的触发标签（数组）。
""" + LANG_RULE + """
输出：{"dream":"…","day_line":"…","ops":[{"op":"confirm","id":"v2","sec":null,"text":null,"ev":["c4"],"pin":null}],"focus":[{"id":null,"text":"…","ev":["e3"],"help":null}],"recent":null,"rupture_turns":0,"repaired":[]}"""

WEEKLY = """你是「记忆整理员」。下面是助理对一位用户的「理解清单」，是每晚一点点攒起来的。请做一次每周整理，只输出 JSON。
只做三件事，拿不准就不动，最多 8 条：
- merge：意思相同、或一条包含另一条的，合并成一条。给 ids 和合并后的 text。一般是同一类（编号首字母相同）；w（他是怎样的人）、v（看重什么）、s（怎样帮他）说的是同一个洞察时，也可以跨这三类合并。b（规矩）、f（摩擦）只能同类合并。标「原话」的条目是用户原话，文字不会被改：同一类的别的条目可以并进它；两条原话不能合并，也不能 reword。
- reword：一条写得啰嗦、带了具体日期数字、或只在某一天成立的，改得更概括，意思不能变。给 ids（只有一个）和 text。
- theme：「近期在忙」里连着出现多天、其实是他长期在做的事的，归纳成一条长期主题。给 ids 和 text。
不许新增没有来源的观察，不许删除条目（过期由程序处理）。
"identity"：一句话写用户的身份（职业、角色、长期在做的事），60 字以内；现有的仍然准确就给 null。只有清单里依据在 3 天以上的条目支持时才改。
""" + LANG_RULE + """
输出：{"ops":[{"op":"merge","ids":["v2","v5"],"text":"…"}],"identity":null}"""

REBUILD = """你是「记忆整理员」。助理对这位用户的「理解清单」需要从过去的记录里补建。下面是过去一段时间里用户亲口说过、已经核对过原话的记忆条目，按天排列。只输出 JSON。
任务：找出在不同日子里反复出现的、关于他为人、看重什么、定下的规矩、希望助理怎么做的观察。清单里没有的用 add 写成条目；已有的用 confirm 补上依据。
另外，他亲口定下的长期规矩或原则（标着「可置顶」、重要度 high 的），哪怕只说过一次，也要收下并填 pin，条数不够时先收这类。
- 每条在 ev 里只列确实说的是这件事的条目编号；同一件事在不同日子说过的都列上，说的不是这件事的不要凑。
- 只在某一个项目、某一天成立的具体决定不要写。
- sec 只能是 who、value、boundaries、strengthen。boundaries 只收用户明确定下的规矩。
- pin（置顶原话）：只用于 value 和 boundaries，别的给 null。标着「可置顶」的条目是用户亲口说的话；他为自己定下的、长期适用的规矩或原则，在 pin 里填那条的 c 编号，程序会把原话原样作为条目文字，text 写你的一句解读。给某个产品、项目定的设计要求不算。拿不准就不填。
- 只写解读，不写具体数字和日期。最多 12 条。
""" + LANG_RULE + """
输出：{"ops":[{"op":"add","id":null,"sec":"value","text":"…","ev":["c3","c41","c77"],"pin":null}]}"""

TAGS = {
    "zh": {"head": "<!-- 「」〔原话〕是用户亲口说的原话，其中的「我」指用户；〔N 天〕在 N 个不同的日子有依据；〔初步〕只见过一两次 -->",
           "explicit": "〔原话{d}〕", "stable": "〔{n} 天 · {d} 起〕", "candidate": "〔初步 · {d}〕", "legacy": "〔旧版〕",
           "theme": "长期在做：", "span": "〔{a} 至 {b}〕", "now": "〔{a} 至今〕", "sep": "；",
           "help": "眼下可以主动做：", "focus": "在忙：", "see": "（见 {days} 流水{extra}）", "join": "、",
           "fold": "- 另有 {n} 条，见 dreams/alignment/UNDERSTANDING.json", "days": "〔{n} 天〕",
           "status": {"explicit": "原话", "stable": "稳定", "candidate": "初步", "suspended": "待确认"}},
    "en": {"head": "<!-- 「」〔quoted〕the user's own words, where \"I\" is the user; 〔N days〕backed on N different days; 〔tentative〕seen once or twice -->",
           "explicit": "〔quoted{d}〕", "stable": "〔{n} days · since {d}〕", "candidate": "〔tentative · {d}〕", "legacy": "〔carried over〕",
           "theme": "Ongoing: ", "span": "〔{a} to {b}〕", "now": "〔since {a}〕", "sep": "; ",
           "help": "Can do now: ", "focus": "Busy with: ", "see": " (see {days} notes{extra})", "join": ", ",
           "fold": "- {n} more, see dreams/alignment/UNDERSTANDING.json", "days": "〔{n} days〕",
           "status": {"explicit": "quoted", "stable": "stable", "candidate": "tentative", "suspended": "unconfirmed"}},
}
PREFIXES = [TAGS[x][k] for x in TAGS for k in ("theme", "help", "focus")]
OLD_HEADS = ("<!-- 〔原话〕用户亲口说的；〔N 天〕在 N 个不同的日子有依据；〔初步〕只见过一两次 -->",  # 原话改成显示原文之前的文件头
             "<!-- 〔quoted〕the user's own words; 〔N days〕backed on N different days; 〔tentative〕seen once or twice -->")


# ==================================================================== 小工具
def d2(d):
    return datetime.strptime(str(d)[:10], "%Y-%m-%d").date()


def ddiff(a, b):
    """a 比 b 晚几天。"""
    return (d2(a) - d2(b)).days


def shift(d, n):
    return (d2(d) + timedelta(days=n)).isoformat()


def mmdd(d):
    return str(d)[5:10] if d else ""


def sha(text):
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()


def clean(v):
    """模型交回的一段文字：不是字符串、是 null 之类的，按没有处理。"""
    if not isinstance(v, str):
        return ""
    t = one_line(v)
    return "" if t.lower() in NULLISH else t


def stem(w):
    """英文词的轻量归并（replies → reply、wants → want），两边一样处理就行。"""
    if len(w) > 4 and w.endswith(("ies", "ied")):
        return w[:-3] + "y"
    for suf in ("ing", "ed", "es", "s"):
        if w.endswith(suf) and len(w) - len(suf) >= 3 and not w.endswith("ss"):
            return w[:-len(suf)]
    return w


def _neg_at(text, i):
    """text[i] 是不是一个真的否定词（「不同」「非常」「特别」这类不算）。"""
    return text[i:i + 2] not in NOT_NEG and text[max(0, i - 1):i + 1] not in NOT_NEG


def toks(text):
    """实词：中文按两字（去掉含虚字、含否定字的，去掉「可以」「今天」这类套话），英文按词（去虚词、轻量归并）。
    「用户」「助理」「the user」先拿掉：每一条都有它们。"""
    low = SUBJ_RX.sub(" ", str(text or "").lower())
    out = set()
    for w in re.findall(r"[a-z][a-z0-9_'’]+", low):
        w = stem(w.replace("’", "'"))
        if w not in SIM_STOP and not NEG_EN.search(w) and len(w) >= 2:
            out.add(w)
    for seg in "".join(ch if CJK_RX.match(ch) else " " for ch in low).split():
        for k in range(len(seg) - 1):
            bg = seg[k:k + 2]
            if bg in FUNC_BIGRAMS or (set(bg) & STOP_CH):
                continue
            if bg not in NOT_NEG and NEG_ZH.search(bg):
                continue
            out.add(bg)
    return out


def sim(a, b):
    """a 的实词有多少比例在 b 里（和检索去重同一种算法，newmem_opt.py:1340-1341，换成只算实词）。"""
    A = toks(a)
    return len(A & toks(b)) / max(1, len(A))


def sim2(a, b):
    """两个方向都算，取小的：一边全包含另一边、但多出很多内容的，不算意思相同。"""
    return min(sim(a, b), sim(b, a))


def share_word(a, b):
    return bool(toks(a) & toks(b))


def related(text, ev):
    """确认、改口的依据和条目说的是同一件事：至少两个共同的实词，或者条目的实词一半以上在依据里。"""
    A, B = toks(text), toks(ev)
    n = len(A & B)
    return n >= 2 or (n >= 1 and n / max(1, len(A)) >= 0.5)


def _negated(cl):
    if NEG_EN.search(cl) or NEG_VERB_RX.search(cl):
        return True
    return any(_neg_at(cl, m.start()) for m in NEG_ZH.finditer(cl))


def polar(text):
    """每个实词在否定之下还是之外：按小句切开（「但」「不过」也算断开），有真否定词的小句里的实词都算被否定。
    返回 (肯定的, 否定的)。按整个小句算、不按否定词的前后算：中文常把话题放在否定词前面，
    「群之间的信息绝不能互相串用」和「不能让群之间的信息互相串了」说的是同一件事。"""
    pos, neg = set(), set()
    for cl in POLAR_RX.split(str(text or "")):
        if not cl:
            continue
        (neg if _negated(cl) else pos).update(toks(cl))
    return pos, neg


def neg_conflict(a, b):
    """同一个实词在一边被否定、另一边没有（「喜欢表格」对「不喜欢表格」）。只在一边出现的否定不算：
    「用户把隐私放在第一位」对原话「隐私是第一位的……不能让群之间的信息互相串了」，否定的是另一半，不冲突。"""
    pa, na = polar(a)
    pb, nb = polar(b)
    for t in toks(a) & toks(b):
        sa = "m" if (t in pa and t in na) else "n" if t in na else "p"
        sb = "m" if (t in pb and t in nb) else "n" if t in nb else "p"
        if "m" not in (sa, sb) and sa != sb:
            return True
    return False


def supports(quote, text, D=None):
    """只做影子统计，不拦任何操作：旧的词面原话判定——用户的原话撑不撑得住这句文字。真模型重放里它误判的远多于挡对的
    （近义说法、话题前置、正面改写都会误判，反义和丢掉限定范围反而拦不住），所以原话改成「置顶原文」（pinned），这里只留着对比。
    - 至少 2 个共同实词；
    - 文字的实词至少六成出自原话（deep_quote_precision 0.6）：这一条主要是用户自己的话，不是整理员编的；
      0.5 时「重视隐私和群之间的信息隔离」能被「我重视隐私，但群里的信息怎么用都行」撑住，意思却是反的；
    - 原话的实词至少两成出现在文字里（deep_quote_coverage 0.2）：说的是原话里的事，不是长消息里顺带的一个词；
    - 同一个实词不能一边被否定、一边没有。"""
    get = D or DEEPEN.get
    Q, X = toks(quote), toks(text)
    n = len(Q & X)
    return n >= 2 and n / max(1, len(X)) >= get("deep_quote_precision") and n / max(1, len(Q)) >= get("deep_quote_coverage") \
        and not neg_conflict(text, quote)


NEG_TAIL_EN = ("not", "never", "dont", "doesnt", "didnt", "cant", "cannot", "wont", "isnt", "arent", "shouldnt", "wouldnt")


def cut_after_negation(quote, msg):
    """原话是不是从否定词后面截下来的：消息里紧挨在原话前面的是「不」「没」「别」……（「不同」「非常」这类不算）或 not、don't。
    省略号拼接的原话只看第一段。"""
    first = norm(SPLICE_RX.split(quote or "")[0])
    hay = norm(msg)
    i = hay.find(first) if first else -1
    if i <= 0:
        return False
    if hay[i - 1] in "不没别勿未非无" and hay[i - 1:i + 1] not in NOT_NEG:
        return True
    return hay[:i].endswith(NEG_TAIL_EN)


def cut_one(text, cap):
    """截到 cap 以内：有完整的句子（至少 7 个字）就截在最后一个句末，没有才硬截、加省略号。"""
    t = one_line(text)
    if len(t) <= cap:
        return t
    m = max(t[:cap].rfind(x) for x in ["。", "！", "？", "；", ". ", "! ", "? ", "; "])
    return t[:m + 1].strip() if m >= 6 else t[:cap - 1].rstrip() + "…"


def text_cap(t):
    return 80 if cjk_ratio(t) > 0.2 else 200


def text_ok(sec, text):
    """add、revise、replace 的文字检查。不过关返回原因。"""
    if not text:
        return "no_text"
    if looks_secret(text):
        return "secret"
    if len(text) > text_cap(text):
        return "too_long"
    if sec in ("who", "value") and DATE_RX.search(text):
        return "has_number"
    return None


def as_items(v, depth=0):
    """模型交回的数组：字符串先按 JSON 解析，单个对象包成数组，嵌套的数组摊平，其余丢弃。"""
    if depth > 3:
        return []
    if isinstance(v, str):
        s = v.strip()
        if s[:1] in ("[", "{"):
            try:
                return as_items(json.loads(s), depth + 1)
            except Exception:
                return []
        return []
    if isinstance(v, dict):
        if any(k in v for k in ("op", "text", "ev", "id", "ids")):
            return [v]
        for x in v.values():
            if isinstance(x, list):
                return as_items(x, depth + 1)
        return []
    if isinstance(v, list):
        out = []
        for x in v:
            out += [x] if isinstance(x, dict) else as_items(x, depth + 1) if isinstance(x, (list, str)) else []
        return out
    return []


def ref_ids(v, pat=r"(?<![a-z])[ce]\d+(?!\d)"):
    """依据编号：c1、E2、"[c3]"、"c1, c2" 都认，去重保序。"""
    if isinstance(v, str):
        return list(dict.fromkeys(re.findall(pat, v.lower())))
    if isinstance(v, (list, tuple)):
        out = []
        for x in v:
            out += ref_ids(x, pat)
        return list(dict.fromkeys(out))
    return []


def one_id(v):
    ids = ref_ids(v if isinstance(v, (str, list)) else "", r"(?<![a-z])[a-z]\d+(?!\d)")
    return ids[0] if ids else None


def norm_sec(v):
    s = str(v or "").strip().lower()
    return SEC_ALIAS.get(s, s)


def parse_threads(lines):
    """修复线程：[(触发标签, {消息编号})]。"""
    out = []
    for l in lines:
        m = re.search(r"trigger:\s*([^,}]*)", l)
        ids = re.search(r"message_ids:\s*\[([^\]]*)\]", l)
        if m:
            out.append((m.group(1).strip(), {x.strip() for x in (ids.group(1).split(",") if ids else []) if x.strip()}))
    return out


# ==================================================================== 清单
def empty():
    return {"version": 1, "updated": None, "stable_rev": 0, "recent_rev": 0, "stable_hash": "", "recent_hash": "",
            "identity": {"text": "", "since": None}, "recent": {"text": "", "day": None},
            "seq": {}, "active": [], "nights": 0, "render": {"hash": "", "lines": []}, "items": []}


def parse_list(text):
    """读清单；不是合法的清单返回 None。"""
    try:
        d = json.loads(text)
    except Exception:
        return None
    if not isinstance(d, dict) or not isinstance(d.get("items"), list):
        return None
    out = empty()
    for k in out:
        if k in d and isinstance(d[k], type(out[k])) or (k in d and out[k] is None):
            out[k] = d[k]
    out["items"] = [i for i in d["items"] if isinstance(i, dict) and i.get("id") and i.get("sec") in PREFIX and isinstance(i.get("text"), str)]
    for it in out["items"]:
        it.setdefault("days", [])
        it.setdefault("ev", [])
        it.setdefault("n", len(it["days"]))
        it.setdefault("kind", "inferred")
        it.setdefault("status", "candidate")
        it.setdefault("first", (it["days"] or [None])[0])
        it.setdefault("last", (it["days"] or [None])[-1])
    return out


def new_item(lst, sec, text, day, kind="inferred", src=None):
    p = PREFIX[sec]
    ids = {i["id"] for i in lst["items"]}
    n = lst["seq"].get(p, 0) + 1
    while f"{p}{n}" in ids:
        n += 1
    lst["seq"][p] = n
    it = {"id": f"{p}{n}", "sec": sec, "layer": LAYER[sec], "kind": kind, "status": "stable" if kind == "explicit" else "candidate",
          "text": text, "first": day, "last": day, "n": 0, "days": [], "ev": [], "revised": None}
    if src:
        it["src"] = src
    if sec == "focus":
        it["help"] = None
    lst["items"].append(it)
    return it


def add_day(it, d):
    if d in it["days"]:
        return False
    days = sorted(set(it["days"]) | {d})
    if len(days) > 31:  # 留首日和最近 30 天，n 记总数
        days = [days[0]] + days[-30:]
    it["days"] = days
    it["n"] = int(it.get("n") or 0) + 1
    it["first"] = min(x for x in (it.get("first"), d) if x)
    it["last"] = max(x for x in (it.get("last"), d) if x)
    return True


def add_ev(it, evs):
    """依据：每条留首次加最近 4 次；原话片段不超过 80 字，过一遍凭证遮蔽。
    用过的条目号、消息号另外全记着（cids、mids），「忘掉」按编号定点清除时一条不漏。"""
    seen, out = set(), []
    for e in list(it.get("ev") or []) + [{"d": e["d"], "claim": e.get("claim"), "msg": list(e.get("msg") or [])[:6],
                                          "q": mask_secrets(one_line(e.get("q")))[:80], "x": bool(e.get("x"))} for e in evs]:
        key = (e.get("d"), e.get("claim") or e.get("q"))
        if key in seen:
            continue
        seen.add(key)
        out.append(e)
    out.sort(key=lambda e: str(e.get("d") or ""))
    it["ev"] = out if len(out) <= 5 else [out[0]] + out[-4:]
    it["cids"] = sorted(set(it.get("cids") or []) | {e["claim"] for e in evs if e.get("claim")})[-300:]
    it["mids"] = sorted(set(it.get("mids") or []) | {m for e in evs for m in (e.get("msg") or [])})[-300:]


def eff_days(it):
    """有效天数：完整的日子 + 算半天的日子（两次抵一天）。"""
    return int(it.get("n") or 0) + len(it.get("soft") or []) // 2


def status_for(it, D):
    if it.get("kind") == "explicit":
        return "stable"
    return "stable" if eff_days(it) >= D("deep_promote_days") else "candidate"


def set_status(it, st, day):
    """改状态；第一次变成稳定时记下日子（微调要从这天起满 7 天）。"""
    if st == "stable" and it.get("status") != "stable" and not it.get("stable_since"):
        it["stable_since"] = day
    it["status"] = st


def set_text(it, text):
    """改文字时留下旧说法（最多 3 个）：手改的文件里出现旧说法，认得出是旧的渲染，不当成新写的。"""
    if text != it["text"]:
        it["prev"] = ([x for x in (it.get("prev") or []) if x != it["text"]] + [it["text"]])[-3:]
        it["text"] = text


def retire(it, why, day):
    it["status"] = "retired"
    it["why"] = why
    it["ended"] = day


def in_use(lst, sec=None):
    return [i for i in lst["items"] if i["status"] in IN_USE and (sec is None or i["sec"] == sec)]


def counts(lst):
    c = {"in_use": 0, "stable": 0, "candidate": 0, "suspended": 0, "dormant": 0, "retired": 0, "explicit": 0, "focus": 0}
    for it in lst["items"]:
        c[it["status"]] = c.get(it["status"], 0) + 1
        if it["status"] in IN_USE:
            c["in_use"] += 1
            c["explicit"] += it.get("kind") == "explicit"
            c["focus"] += it["sec"] == "focus"
    return c


def new_cnt():
    return {"ops": 0, "added": 0, "confirmed": 0, "revised": 0, "replaced": 0, "resolved": 0, "focus": 0, "rejected": 0,
            "pinned": 0, "ignored": 0, "soft": 0, "why": {}, "conv": {}, "samples": [], "shadow": {}, "shadow_samples": []}


def _conv(cnt, k):
    """不算丢弃的改判：新增改成确认、微调降级为新增、改口降级为新增。"""
    cnt["conv"][k] = cnt["conv"].get(k, 0) + 1


def _rej(cnt, why, op=None):
    cnt["rejected"] += 1
    cnt["why"][why] = cnt["why"].get(why, 0) + 1
    if len(cnt["samples"]) < 5:
        cnt["samples"].append({"why": why, "op": str((op or {}).get("op"))[:12], "id": str((op or {}).get("id"))[:12]})


# ==================================================================== 校验并应用操作（第 10 节的校验表）
SPLICE_RX = re.compile(r"……|\.\.\.+|…")


LEAD_RX = re.compile(r"^\s*(?:好的|好吧|好|嗯嗯|嗯|行|对的|对|是的|OK|ok|Okay|okay|那|哦)\s*[，,、。！!~～\s]+")  # 开头的语气词


def pin_quote(q):
    """置顶用的原话：去掉开头的语气词（「好的，」「嗯，」），剩下的仍是原话里连着的一段。"""
    q = one_line(q)
    while True:
        q2 = LEAD_RX.sub("", q, count=1)
        if q2 == q or not q2.strip():
            return q
        q = q2


def pinnable(c, cap=80):
    """这条记忆条目能不能置顶成原话：用户在私聊里亲口说的偏好或纠正（x，见 DeepenMixin._deep_explicit），原话是连着的一段，
    而且是短短一句（中文 80 字、英文 240 字以内）：长长一段多半是某件具体事情的要求，不是能管很久的规矩，按推断收。"""
    q = pin_quote(c.get("quote") or "")
    lim = cap if cjk_ratio(q) > 0.2 else cap * 3
    return bool(c.get("x")) and bool(q) and not SPLICE_RX.search(q) and len(q) <= lim


def claim_ref(d, c):
    """材料里一条记忆条目的编号表项（每晚复盘和补建共用）。"""
    q = c.get("quote") or ""
    return {"d": d, "claim": c["id"], "msg": list(c.get("sources") or []), "q": q or c["text"], "quote": q,
            "x": bool(c.get("x")), "pin_ok": pinnable(c), "sal": c["salience"], "ckind": c["kind"], "full": f"{c['text']} {q}"}


def pinned(sec, op, refs):
    """模型要置顶的原话（op 的 pin 填一个 c 编号）。程序只核对事实，不判断意思。返回 (编号表项, 不成立的原因)；没填 pin 返回 (None, None)。
    - 只给 value 和 boundaries；value 还要求重要度 high；
    - 那一条是用户在私聊里亲口说的偏好或纠正，原话在那条消息里逐字找得到、是连着的一段（pin_ok）。"""
    raw = op.get("pin")
    if raw is None or raw is False or str(raw).strip().lower() in NULLISH:
        return None, None
    ks = ref_ids(raw, r"(?<![a-z])c\d+(?!\d)")
    e = refs.get(ks[0]) if ks else None
    if e is None or not e.get("claim"):
        return None, "pin_bad_ref"
    if sec not in ("value", "boundaries"):
        return None, "pin_bad_sec"
    if not e.get("x"):
        return None, "pin_not_x"
    if not e.get("pin_ok"):
        return None, "pin_not_quote"  # 省略号拼接的，或者太长
    if sec == "value" and e.get("sal") != "high":
        return None, "pin_not_high"
    if looks_secret(e.get("quote")):
        return None, "pin_secret"
    return e, None


def pin_text(e):
    """置顶原话的条目文字：用户的原话本身（一行、去掉开头的语气词、遮蔽凭证）。"""
    return cut_sentence(mask_secrets(pin_quote(e["quote"])), 240)


def pin_meta(it, e, gloss):
    """置顶的来源和模型的一句解读（解读只存着，不显示，也不带原话的权威）。"""
    it["pin"], it["pin_d"] = e["claim"], e["d"]
    g = clean(gloss)
    if g and not looks_secret(g):
        it["gloss"] = cut_sentence(mask_secrets(one_line(g)), 160)


def _shadow(cnt, what, **kw):
    """影子统计：旧的词面规则（supports、related、neg_conflict）会拦下、现在照收的操作。只记不拦，留给人工抽查。"""
    cnt["shadow"][what] = cnt["shadow"].get(what, 0) + 1
    if len(cnt["shadow_samples"]) < 20:
        cnt["shadow_samples"].append(dict(what=what, **{k: one_line(v)[:120] if isinstance(v, str) else v for k, v in kw.items()}))


def _lexical_ok(text, evs):
    """旧的确认把关（至少两个共同实词、意思没反过来），现在只做影子统计。"""
    return any(related(text, e["full"]) and not neg_conflict(text, e["full"]) for e in evs)


def _about(it, evs):
    """依据和这条说的是同一件事：和条目文字（或置顶时的解读）至少有一个共同实词。宽松，只挡完全不沾边的；意思由模型判断。"""
    return [e for e in evs if share_word(it["text"], e["full"]) or (it.get("gloss") and share_word(it["gloss"], e["full"]))]


def _ek(e):
    return e.get("claim") or (e.get("d"), e.get("q"))


def _confirm(it, evs, day, rebuild, D):
    """加依据：一晚最多加 1 天（取依据里最近的那天；同一晚不管经过哪个函数都只加一次，记在条目的 gained_on 上）。
    补建时按依据的日期加，但只算和这条至少有一个共同实词的依据，不凑天数；一条都不沾边时只算最近的那天。
    依据的 x 照事实存：是不是用户在私聊里亲口说的偏好或纠正。"""
    use = evs
    if rebuild:
        use = _about(it, evs) or sorted(evs, key=lambda e: str(e.get("d") or ""))[-1:]
    days = sorted({e["d"] for e in use if e.get("d")})
    new = [d for d in days if d not in it["days"]]
    if not rebuild:
        new = [] if it.get("gained_on") == day else new[-1:]
    for d in new:
        add_day(it, d)
    if new and not rebuild:
        it["gained_on"] = day
    if it.get("soft"):
        it["soft"] = [x for x in it["soft"] if x not in it["days"]]
    add_ev(it, evs)
    if it["status"] in ("suspended", "dormant"):
        set_status(it, status_for(it, D), day)
    return bool(new)


def _soft(it, evs, day):
    """依据和条目一个共同实词都没有的确认：不丢，只算半天（两次抵一天）。同一条一晚最多半天，已经算过整天的日子不重复算。
    错的确认（比如把玩游戏当成本人的生活）最多让一条本来就有依据的观察早点转正，不会造出新内容。返回是否记上了。"""
    if it.get("soft_on") == day or it.get("gained_on") == day:
        return False
    ds = sorted({e["d"] for e in evs if e.get("d")})
    d = ds[-1] if ds else day
    if d in (it.get("days") or []) or d in (it.get("soft") or []):
        return False
    it["soft"] = sorted(set(it.get("soft") or []) | {d})[-60:]
    it["soft_on"] = day
    it["last"] = max(x for x in (it.get("last"), d) if x)
    add_ev(it, evs)
    return True


def _dup(lst, sec, text, D, skip=None):
    best, score = None, 0.0
    for it in lst["items"]:
        if it["sec"] != sec or it["status"] == "retired" or it is skip:
            continue
        s = sim(text, it["text"])
        if s >= D("deep_sim_dup") and s > score:
            best, score = it, s
    return best


def _new(lst, sec, text, evs, day, D, rebuild, kind, pin=None, gloss=None):
    it = new_item(lst, sec, text, day, kind)
    it["days"], it["n"], it["first"], it["last"] = [], 0, None, None
    if pin is not None:
        pin_meta(it, pin, gloss)
    _confirm(it, evs, day, rebuild, D)
    it["first"] = it["first"] or day
    it["last"] = it["last"] or day
    set_status(it, status_for(it, D), day)
    return it


def _same_pin(lst, sec, e):
    """同一句原话（归一化后相同）或同一条记忆条目已经置顶过的条目。"""
    key = norm(pin_text(e))
    return next((i for i in lst["items"] if i["sec"] == sec and i.get("kind") == "explicit" and i["status"] != "retired"
                 and (i.get("pin") == e["claim"] or norm(i["text"]) == key)), None)


def _add_pin(lst, sec, text, evs, e, day, D, cnt, night, rebuild):
    """置顶一条原话。已经置顶过同一句：改为确认。超过每节每晚的置顶配额：返回 None，按推断收。"""
    same = _same_pin(lst, sec, e)
    if same is not None:
        _confirm(same, evs, day, rebuild, D)
        cnt["confirmed"] += 1
        _conv(cnt, "pin_to_confirm")
        return same
    if not rebuild and night["pinned"].get(sec, 0) >= D("deep_max_pin"):
        _conv(cnt, "pin_cap")
        return None
    it = _new(lst, sec, pin_text(e), evs, day, D, rebuild, "explicit", pin=e, gloss=text)
    night["pinned"][sec] = night["pinned"].get(sec, 0) + 1
    cnt["added"] += 1
    cnt["pinned"] += 1
    if text and not supports(e["quote"], text, D):
        _shadow(cnt, "pin_text_not_supported", quote=e["quote"], text=text)
    return it


def _with(evs, e):
    return evs if e is None or any(x is e for x in evs) else evs + [e]


def _add(lst, sec, text, evs, op, day, D, cnt, night, rebuild, secs, refs=None):
    if sec not in secs:
        return _rej(cnt, "bad_sec", op)
    e, why = pinned(sec, op, refs or {})
    if why:
        _conv(cnt, why)  # 置顶不成立：按推断收，下面照常校验
    if e is not None:
        got = _add_pin(lst, sec, text, _with(evs, e), e, day, D, cnt, night, rebuild)
        if got is not None:
            return got
    why = text_ok(sec, text)
    if why == "too_long":  # 截到一句再收，不整条丢掉
        cut = cut_one(text, text_cap(text))
        if cut and text_ok(sec, cut) is None:
            text, why = cut, None
            _conv(cnt, "cut_long")
    if why:
        return _rej(cnt, why, op)
    if sec == "boundaries" and not any(x.get("x") for x in evs):  # 规矩只收用户亲口说过的：依据里要有他在私聊里说的偏好或纠正
        return _rej(cnt, "not_user_words", op)
    if sec == "boundaries" and not _lexical_ok(text, [x for x in evs if x.get("x")]):
        _shadow(cnt, "boundary_words_differ", text=text, quote=next(x["q"] for x in evs if x.get("x")))
    dup = _dup(lst, sec, text, D)
    if dup is not None:  # 和已有的一条说的是同一件事：改为确认（休眠、下架的也就此复活）
        if not _about(dup, evs):
            return _rej(cnt, "no_overlap", op)
        _confirm(dup, evs, day, rebuild, D)
        cnt["confirmed"] += 1
        _conv(cnt, "add_to_confirm")
        return dup
    if not rebuild and night["added"].get(sec, 0) >= D("deep_max_add"):
        return _rej(cnt, "add_cap", op)
    it = _new(lst, sec, text, evs, day, D, rebuild, "inferred")
    night["added"][sec] = night["added"].get(sec, 0) + 1
    cnt["added"] += 1
    return it


def apply_ops(lst, ops, refs, day, D, *, rebuild=False):
    """逐条校验并应用操作。不过关的丢弃并计数，不改任何东西。返回计数。
    程序只管事实和速度：依据编号对得上、原话确实是用户私聊里说的、一晚加几天、一晚新增几条、一晚改掉几条稳定或原话条目；
    「这条依据说的是不是这件事」交给模型，程序只挡完全不沾边的（一个共同实词都没有），同一条依据一晚最多撑 2 个确认。"""
    cnt = new_cnt()
    secs = REBUILD_SECS if rebuild else SECS
    allowed = ("add", "confirm") if rebuild else ("confirm", "add", "revise", "replace", "resolve")
    ops = as_items(ops)
    cnt["ops"] = len(ops)
    cap = D("deep_max_ops")
    for op in ops[cap:]:
        _rej(cnt, "over_cap", op)
    by_id = {i["id"]: i for i in lst["items"]}
    night = {"added": {}, "pinned": {}, "replaced_firm": 0, "ev_use": {}}  # 这一晚：每节新增、置顶了几条；改了几条稳定或原话条目；每条依据撑了几个确认

    def keep(got):
        if isinstance(got, dict):
            by_id[got["id"]] = got
    for op in ops[:cap]:
        name = str(op.get("op") or "").strip().lower()
        if name not in allowed:
            _rej(cnt, "bad_op", op)
            continue
        keys = ref_ids(op.get("ev"))
        evs = [refs[k] for k in keys if k in refs]
        if not keys:
            _rej(cnt, "no_ev", op)
            continue
        if not evs:
            _rej(cnt, "bad_ev", op)
            continue
        text = clean(op.get("text"))
        it = by_id.get(one_id(op.get("id")))
        if text and (norm_sec(op.get("sec")) if name == "add" else (it or {}).get("sec")) == "frictions":
            text = FRICTION_DATE_RX.sub("", text).strip()  # 摩擦行的日期由渲染加，模型写在开头的去掉，免得「11-28 2026-11-28：」
        if name == "add":
            keep(_add(lst, norm_sec(op.get("sec")), text, evs, op, day, D, cnt, night, rebuild, secs, refs))
            continue
        if name == "confirm" and it is None and text and norm_sec(op.get("sec")) in secs:  # 编号填错（空的、填成 c 编号），但写了新观察
            _conv(cnt, "confirm_to_add")
            keep(_add(lst, norm_sec(op.get("sec")), text, evs, op, day, D, cnt, night, rebuild, secs, refs))
            continue
        if it is None or it["status"] in ("dormant", "retired"):
            _rej(cnt, "no_item", op)
            continue
        if name == "confirm":
            e, why = pinned(it["sec"], op, refs)
            if why:
                _conv(cnt, why)
            evs = [x for x in _with(evs, e) if night["ev_use"].get(_ek(x), 0) < 2]
            if not evs:
                _rej(cnt, "ev_reused", op)
                continue
            if not _about(it, evs):  # 一个共同实词都没有：说的是不是这件事程序分不清，这次只算半天
                if _soft(it, evs, day):
                    cnt["soft"] += 1
                    for x in evs:
                        night["ev_use"][_ek(x)] = night["ev_use"].get(_ek(x), 0) + 1
                else:
                    _rej(cnt, "no_overlap", op)
                continue
            if not _lexical_ok(it["text"] + " " + (it.get("gloss") or ""), evs):
                _shadow(cnt, "confirm_words_differ", item=it["text"], ev=evs[0]["full"])
            _confirm(it, evs, day, rebuild, D)
            for x in evs:
                night["ev_use"][_ek(x)] = night["ev_use"].get(_ek(x), 0) + 1
            if e is not None and it.get("kind") != "explicit" and it["sec"] in ("value", "boundaries") \
                    and (rebuild or night["pinned"].get(it["sec"], 0) < D("deep_max_pin")) and _same_pin(lst, it["sec"], e) is None:
                old = it["text"]  # 用户今天亲口说了：这条推断升为原话，文字换成原话，原来的说法留作解读
                set_text(it, pin_text(e))
                pin_meta(it, e, old)
                it["kind"] = "explicit"
                set_status(it, "stable", day)
                night["pinned"][it["sec"]] = night["pinned"].get(it["sec"], 0) + 1
                cnt["pinned"] += 1
            cnt["confirmed"] += 1
        elif name == "revise":
            why = text_ok(it["sec"], text)
            if why:
                _rej(cnt, why, op)
                continue
            since = max([x for x in (it.get("revised"), it.get("stable_since") or it.get("first")) if x] or [day])
            gap = it["status"] == "stable" and ddiff(day, since) < D("deep_revise_gap")
            if it.get("kind") == "explicit" or gap or sim2(text, it["text"]) < D("deep_sim_revise") or neg_conflict(text, it["text"]):
                _conv(cnt, "revise_to_add")  # 降级为新增（初步），旧条目不动
                if it.get("kind") == "explicit":
                    _rej(cnt, "explicit", op)
                keep(_add(lst, it["sec"] if it["sec"] in secs else "", text, evs, dict(op, pin=None), day, D, cnt, night, rebuild, secs, refs))
                continue
            set_text(it, text)
            it["revised"] = day
            _confirm(it, evs, day, rebuild, D)
            cnt["revised"] += 1
        elif name == "replace":
            firm = it["status"] == "stable" or it.get("kind") == "explicit"
            if firm and night["replaced_firm"] >= 1:  # 一晚最多改掉一条稳定或原话条目
                _rej(cnt, "replace_cap", op)
                continue
            if not any(x.get("x") for x in evs):  # 改口必须有用户在私聊里亲口说的偏好或纠正
                _rej(cnt, "not_user_words", op)
                continue
            e, why = pinned(it["sec"], op, refs)
            if why:
                _conv(cnt, why)
            if e is None:
                why = text_ok(it["sec"], text)
                if why:
                    _rej(cnt, why, op)
                    continue
                if not rebuild and night["added"].get(it["sec"], 0) >= D("deep_max_add"):
                    _rej(cnt, "add_cap", op)
                    continue
            elif not rebuild and night["pinned"].get(it["sec"], 0) >= D("deep_max_pin"):
                _rej(cnt, "pin_cap", op)
                continue
            if not any(related(text or "", x["full"]) or related(it["text"], x["full"]) for x in evs if x.get("x")):
                _shadow(cnt, "replace_words_differ", item=it["text"], text=text or "", ev=next(x["full"] for x in evs if x.get("x")))
            if it.get("kind") == "explicit" and e is None:
                # 原话条目只能被新的原话取代：新的一条按推断收下（规矩收不了），旧的原话不动
                if it["sec"] == "boundaries":
                    _rej(cnt, "replace_not_pinned", op)
                    continue
                keep(_new(lst, it["sec"], text, evs, day, D, rebuild, "inferred"))
                night["added"][it["sec"]] = night["added"].get(it["sec"], 0) + 1
                _conv(cnt, "replace_to_add")
                cnt["added"] += 1
                continue
            if e is not None:
                nu = _new(lst, it["sec"], pin_text(e), _with(evs, e), day, D, rebuild, "explicit", pin=e, gloss=text)
                night["pinned"][it["sec"]] = night["pinned"].get(it["sec"], 0) + 1
                cnt["pinned"] += 1
            else:
                nu = _new(lst, it["sec"], text, evs, day, D, rebuild, "inferred")
                night["added"][it["sec"]] = night["added"].get(it["sec"], 0) + 1
            keep(nu)
            retire(it, "replaced", day)
            it["replaced_by"] = nu["id"]
            night["replaced_firm"] += firm
            cnt["replaced"] += 1
        elif name == "resolve":
            if it["sec"] != "frictions" or it.get("kind") == "explicit":
                _rej(cnt, "not_friction", op)
                continue
            retire(it, "resolved", day)
            cnt["resolved"] += 1
    return cnt


def apply_focus(lst, focus, refs, day, D, cnt=None):
    """「在忙」：近几天层，每晚可换文字；有依据才收。和 apply_ops 同一晚，一条最多加 1 天（gained_on）。"""
    cnt = cnt if cnt is not None else new_cnt()
    for f in as_items(focus)[:D("deep_max_focus")]:
        evs = [refs[k] for k in ref_ids(f.get("ev")) if k in refs]
        text = clean(f.get("text"))
        if not evs:  # 多是「今天没提到、仍在进行」的旧事项：程序本来就留着它，不算被拒
            cnt["ignored"] = cnt.get("ignored", 0) + 1
            continue
        if not text or looks_secret(text):
            _rej(cnt, "focus_text", f)
            continue
        text = cut_sentence(text, 120 if cjk_ratio(text) > 0.2 else 300)
        hp = clean(f.get("help"))
        hp = cut_sentence(hp, 80 if cjk_ratio(hp) > 0.2 else 200) if hp and not looks_secret(hp) else None
        it = next((i for i in lst["items"] if i["id"] == one_id(f.get("id")) and i["sec"] == "focus" and i["status"] != "retired"), None)
        it = it or _dup(lst, "focus", text, D)
        if it is None:
            it = _new(lst, "focus", text, evs, day, D, False, "inferred")
        else:
            set_text(it, text)
            _confirm(it, evs, day, False, D)
        it["help"] = hp
        cnt["focus"] += 1
    return cnt


def link_threads(lst, threads):
    """摩擦和修复线程挂钩：依据的消息出现在某条线程里，就记下它的触发标签，线程关了摩擦跟着了结。"""
    for it in in_use(lst, "frictions"):
        msgs = {m for e in it["ev"] for m in (e.get("msg") or [])} | set(it.get("mids") or [])
        thr = sorted({t for t, ids in threads if ids & msgs})
        if thr:
            it["thr"] = sorted(set(it.get("thr") or []) | set(thr))


# ==================================================================== 转正、晋升、过期（全部由程序做，按逻辑时间）
def promote(lst, day, D):
    """3 个不同的日子有依据：初步 → 稳定。在忙的事 14 天里出现满 3 天：晋升为长期在做的主题。返回转正和晋升的条数。"""
    n = 0
    by_id = {i["id"]: i for i in lst["items"]}
    for it in lst["items"]:
        if it["status"] in SHOWN and it["sec"] != "focus":
            st = status_for(it, D)
            n += it["status"] == "candidate" and st == "stable"
            set_status(it, st, day)
    for k in in_use(lst, "focus"):
        th = by_id.get(k.get("theme"))
        if th is not None and th["status"] == "retired":
            th = None
        if th is None:
            recent = [d for d in k["days"] if 0 <= ddiff(day, d) < D("deep_theme_window")]
            if len(recent) >= D("deep_theme_days"):
                th = new_item(lst, "theme", k["text"], k["first"])
                th["days"], th["n"], th["ev"] = list(k["days"]), int(k.get("n") or len(k["days"])), copy.deepcopy(k["ev"])
                th["cids"], th["mids"] = list(k.get("cids") or []), list(k.get("mids") or [])
                th["first"], th["last"] = k["first"], k["last"]
                set_status(th, status_for(th, D), day)
                k["theme"] = th["id"]
                by_id[th["id"]] = th
                n += 1
        else:
            for d in k["days"]:
                add_day(th, d)
            th["cids"] = sorted(set(th.get("cids") or []) | set(k.get("cids") or []))[-300:]
            th["mids"] = sorted(set(th.get("mids") or []) | set(k.get("mids") or []))[-300:]
            if th["status"] == "dormant":
                set_status(th, status_for(th, D), day)
    return n


def expire(lst, day, D, superseded=(), threads=None):
    """过期和下架。原话条目在两个不同的日子出现过（或是用户手写的）就不过期；只说过一次的，按推断条目的规则
    （90 天且其后 20 个活跃日没再出现）收进休眠，不删，再被确认就回来。依据被新条目取代的先下架、等重新确认。
    近况一句也按「在忙」的规则过期。
    返回过期（含下架、休眠）的条数。"""
    act = sorted(set(lst.get("active") or []))

    def after(d):
        return sum(1 for a in act if d < a <= day)
    open_t = {t for t, _ in threads} if threads is not None else None
    n = 0
    rc = lst.get("recent") or {}
    if rc.get("text") and rc.get("day") and ddiff(day, rc["day"]) >= D("deep_ttl_focus") and after(rc["day"]) >= D("deep_active_days"):
        lst["recent"] = {"text": "", "day": None}
        n += 1
    for it in lst["items"]:
        st = it["status"]
        if st in ("retired", "dormant"):
            continue
        claims = [e.get("claim") for e in it.get("ev") or [] if e.get("claim")]
        if superseded and claims and claims[-1] in superseded and st != "suspended":
            it["status"] = "suspended"
            n += 1
            continue
        if it.get("kind") == "explicit" and (int(it.get("n") or 0) >= 2 or it.get("src") == "hand"):
            continue
        last = it.get("last") or it.get("first") or day
        age, sec = ddiff(day, last), it["sec"]
        if sec == "focus":
            if age >= D("deep_ttl_focus") and after(last) >= D("deep_active_days"):
                retire(it, "expired", day)
                n += 1
        elif sec == "frictions":
            if age >= D("deep_ttl_friction") and after(last) >= D("deep_active_days"):
                retire(it, "expired", day)
                n += 1
            elif it.get("thr") and open_t is not None and not (set(it["thr"]) & open_t):
                retire(it, "repaired", day)
                n += 1
        elif sec == "theme":
            if age >= D("deep_ttl_theme") and after(last) >= D("deep_active_days"):
                it["status"] = "dormant"
                n += 1
        else:
            first = it.get("first") or day
            if it.get("src") == "legacy" and not it.get("n") and sec != "boundaries" \
                    and ddiff(day, first) >= D("deep_legacy_ttl") and after(first) >= D("deep_active_days"):
                it["status"] = "dormant"
                n += 1
            elif age >= D("deep_dormant") and after(last) >= D("deep_dormant_active"):
                it["status"] = "dormant"
                n += 1
    retired = sorted([i for i in lst["items"] if i["status"] == "retired"], key=lambda i: str(i.get("ended") or ""))
    dormant = sorted([i for i in lst["items"] if i["status"] == "dormant"], key=lambda i: str(i.get("last") or ""))
    drop = {id(i) for i in retired[:-100]} | {id(i) for i in dormant[:-200]}  # 存档留最近 100 条、休眠留 200 条
    if drop:
        lst["items"] = [i for i in lst["items"] if id(i) not in drop]
    return n


# ==================================================================== 每晚的材料（3.5）
def _claim_line(k, c):
    """一条记忆条目：编号 [类型|重要度(|可置顶)] 正文｜「原话」。可置顶：用户在私聊里亲口说的、原话逐字核对过（见 pinnable）。"""
    q = f"｜「{one_line(c['quote'])[:120]}」" if c.get("quote") else ""
    pin = "|可置顶" if pinnable(c) else ""
    return f"{k} [{c['kind']}|{c['salience']}{pin}] {one_line(c['text'])[:160]}{q}"


def pick_claims(claims, cap):
    """条目单独成块全带；超了按重要度取（偏好、纠正在前，再按 high、medium、low），保持原来的顺序。"""
    lines = [_claim_line("c000", c) for c in claims]
    if sum(len(l) + 1 for l in lines) <= cap:
        return list(claims)
    order = sorted(range(len(claims)), key=lambda i: (claims[i]["kind"] not in EXPLICIT_KINDS, SAL.get(claims[i]["salience"], 1), i))
    keep, used = set(), 0
    for i in order:
        if used + len(lines[i]) + 1 <= cap:
            keep.add(i)
            used += len(lines[i]) + 1
    return [c for i, c in enumerate(claims) if i in keep]


def _sec_cost(secs, k, cut):
    return sum(len(h) + 4 + sum(min(len(l["text"]), cut or 10 ** 9) + 7 for l in ls[:k]) for h, ls in secs)


def fit_sections(secs, budget):
    """一天的事件行按小节均匀取：放不下时每个小节留前 k 行（k 取能放下的最大值）；还不行就每行截到 80 字；每个小节至少一行。"""
    secs = [(h, ls) for h, ls in secs if ls]
    if not secs:
        return []
    maxk = max(len(ls) for _, ls in secs)
    for cut in (None, 80):
        for k in range(maxk, 0, -1):
            if _sec_cost(secs, k, cut) <= budget:
                return [(h, [dict(l, text=l["text"] if not cut or len(l["text"]) <= cut else l["text"][:cut - 1] + "…") for l in ls[:k]])
                        for h, ls in secs]
    out = [(h, [dict(ls[0], text=ls[0]["text"][:39] + "…" if len(ls[0]["text"]) > 40 else ls[0]["text"])]) for h, ls in secs]
    while len(out) > 1 and _sec_cost(out, 1, None) > budget:  # 小节多到一节一行都放不下：从最早的小节开始舍
        out.pop(0)
    return out


def split_budget(costs, budget):
    """并入多天时各天平分额度，用不完的让给别的天。"""
    alloc, rest, left = [0] * len(costs), list(range(len(costs))), budget
    while rest:
        share = left / len(rest)
        small = [i for i in rest if costs[i] <= share]
        if not small:
            for i in rest:
                alloc[i] = int(share)
            break
        for i in small:
            alloc[i] = costs[i]
            left -= costs[i]
        rest = [i for i in rest if i not in small]
    return alloc


def _short(t, cut):
    if not cut:  # 没给长度：不截（迁移补建的清单块就不截）
        return t
    lim = cut if cjk_ratio(t) > 0.2 else cut * 2
    return t if len(t) <= lim else t[:lim - 1].rstrip() + "…"


def list_block(lst, cap, focus=True, secs=("value", "boundaries", "who", "theme", "frictions", "strengthen"), cut=None):
    """材料里的理解清单：只列在用的条目，带编号、状态、天数、最近日期。超上限先舍最旧的初步条目。
    状态一律用中文（原话、稳定、初步、待确认）：提示词是中文的，靠「原话」两个字认出不能微调的条目。
    cut：初步条目的文字截到这么长（中文按字，英文按两倍字符），同样的额度能多放一些，模型才看得到、确认得了旧的初步条目。"""
    st = TAGS["zh"]["status"]
    label = {"value": "[value]", "boundaries": "[boundaries]", "who": "[who]", "theme": "[长期在做]", "frictions": "[frictions]",
             "strengthen": "[strengthen]", "focus": "[近期在忙]"}
    rows = []
    for sec in list(secs) + (["focus"] if focus else []):
        for it in in_use(lst, sec):
            n = eff_days(it)
            if sec == "focus":
                line = f"{it['id']} | {it['text']} | {n} 天 · {mmdd(it['last'])}" + (f" | 可做：{it['help']}" if it.get("help") else "")
            else:
                s = st["explicit"] if it.get("kind") == "explicit" else st.get(it["status"], it["status"])
                tx = f"「{it['text']}」" if it.get("kind") == "explicit" else _short(it["text"], cut) if it["status"] != "stable" else it["text"]
                line = f"{it['id']} | {s} | {tx} | {n} 天 · {mmdd(it['last'])}"
            pri = (0 if it.get("kind") == "explicit" else 1 if it["status"] == "stable" else 2, str(it.get("last") or ""))
            rows.append((sec, mask_secrets(line), pri))
    order = sorted(range(len(rows)), key=lambda i: (rows[i][2][0], [-ord(c) for c in rows[i][2][1]]))
    keep, used = set(), 0
    for i in order:
        if used + len(rows[i][1]) + 1 <= cap:
            keep.add(i)
            used += len(rows[i][1]) + 1
    out = []
    for sec in list(secs) + (["focus"] if focus else []):
        ls = [r[1] for i, r in enumerate(rows) if r[0] == sec and i in keep]
        if ls:
            out += [label[sec]] + ls
    return "\n".join(out) or "（还是空的）"


def build_input(*, day, days, user_name, lang_line, prev_dream, day_lines, lst, threads, claims, events, D):
    """拼每晚复盘的材料，给条目编 c1、c2…，给事件行编 e1、e2…。

    claims：当天（含并入的日子）的用户条目 [{d, id, kind, salience, text, quote, sources, x}]；
    events：{日期: [(小节标题, [{text, msgs}…])…]}。返回 (材料, 编号表)。"""
    refs = {}
    cl = pick_claims(claims, D("deep_claims"))
    cl_lines = []
    for i, c in enumerate(cl):
        k = f"c{i + 1}"
        refs[k] = claim_ref(c["d"], c)
        cl_lines.append(_claim_line(k, c))
    ds = [d for d in days if events.get(d)]
    heads = {d: (f"【{d}】\n" if len(ds) > 1 else "") for d in ds}
    costs = [_sec_cost([(h, ls) for h, ls in events[d] if ls], 10 ** 6, None) + len(heads[d]) for d in ds]
    alloc = split_budget(costs, D("deep_events"))
    ev_lines, n = [], 0
    for d, a in zip(ds, alloc):
        if heads[d]:
            ev_lines.append(heads[d].rstrip())
        for h, ls in fit_sections(events[d], max(200, a - len(heads[d]))):
            ev_lines.append(f"## {h}")
            for l in ls:
                n += 1
                k = f"e{n}"
                refs[k] = {"d": d, "claim": None, "msg": list(l.get("msgs") or []), "q": l["text"], "x": False, "full": l["text"]}
                ev_lines.append(f"{k} {l['text']}")
    wd = WEEK_CN[d2(day).weekday()]
    parts = [lang_line, f"日期：{day}（{wd}）。用户的称呼：{user_name or '未知'}"
             + (f"\n（今晚并入了用户发言不多的 {'、'.join(days[:-1])}，材料按天给出）" if len(days) > 1 else ""),
             f"前一晚的复盘：\n{prev_dream or '（没有）'}",
             "最近几天的主题：\n" + ("\n".join(f"- {mmdd(d)}：{t}" for d, t in day_lines) or "（没有）"),
             "理解清单（编号 | 状态 | 内容 | 依据天数 · 最近一次）：\n" + list_block(lst, D("deep_list_chars"), cut=D("deep_list_cut")),
             f"现有近况：{lst['recent'].get('text') or '（空）'}",
             f"未关闭的修复线程：\n{chr(10).join(threads) or '（没有）'}",
             "今天的记忆条目（编号 [类型|重要度|可置顶] 正文｜原话）：\n" + ("\n".join(cl_lines) or "（没有）"),
             "今天的流水（按小节；编号 时间 事件）：\n" + ("\n".join(ev_lines) or "（没有）")]
    return "\n\n".join(p for p in parts if p), refs


# ==================================================================== 渲染（第 5 节）
def _tag(it, lang, T_):
    if it.get("kind") == "explicit":
        xd = it.get("pin_d") or next((e["d"] for e in it.get("ev") or [] if e.get("x") and e.get("d")), None) or (it.get("first") if it.get("n") else None)
        return T_["explicit"].format(d=(" " + mmdd(xd)) if xd else "")
    if not it.get("n") and it.get("src") in ("legacy", "reimport"):  # 从旧版导入、还没被确认过
        return T_["legacy"]
    if it["status"] == "stable":
        return T_["stable"].format(n=eff_days(it), d=mmdd(it.get("first")))
    return T_["candidate"].format(d=mmdd(it.get("last") or it.get("first")))


def _rank(it):
    """每节先排原话，再排稳定的，有空位才放初步的；同一档里天数多的在前，再按最近一次。"""
    ex = it.get("kind") == "explicit"
    return (0 if ex else 1 if it["status"] == "stable" else 2, -(int(it.get("n") or 0) if it["status"] == "stable" else 0),
            [-ord(c) for c in str(it.get("last") or "")])


def _fill(rows, cap, fold=None):
    """rows：[(行, 编号列表, 可折叠)]，按优先级排好。放得下就放；放不下的跳过，可折叠的计数后折叠成一句指路。"""
    out, used, folded = [], 0, []
    reserve = len(fold.format(n=99)) + 1 if fold else 0
    for line, ids, foldable in rows:
        room = cap - used - (reserve if foldable else 0)
        if len(line) + 1 <= room:
            out.append((line, ids))
            used += len(line) + 1
        elif foldable and fold:
            folded += ids
        elif not out and room > 20:
            out.append((cut_sentence(line, room - 1), ids))
            used += len(out[-1][0]) + 1
    if folded:
        out.append((fold.format(n=len(folded)), folded, "fold"))
    return out


def render(lst, day, lang, D, projects=()):
    """由清单生成 ALIGNMENT_SYNTHESIS.md。返回 (全文, 行和条目的对应)。"""
    T_ = TAGS[lang]
    caps = D("deep_caps")
    items = [i for i in lst["items"] if i["status"] in SHOWN]
    act = sorted(set(lst.get("active") or [])) or [day]
    latest = max(act[-1], day) if day else act[-1]

    def line(it):
        tx = f"「{it['text']}」" if it.get("kind") == "explicit" else it["text"]  # 原话条目显示用户原话本身，加引号
        return mask_secrets(f"- {tx}{_tag(it, lang, T_)}")

    def of(sec):
        return sorted([i for i in items if i["sec"] == sec], key=_rank)

    body = {}
    # who：身份一句、做事方式（原话和稳定的）、长期在做、初步的做事方式
    who = []
    ident = one_line(lst["identity"].get("text"))
    if ident:
        who.append((mask_secrets(ident), ["@identity"], False))
    who += [(line(i), [i["id"]], False) for i in of("who") if i["status"] == "stable"]
    themes = of("theme")
    if themes:
        segs, ids = [], []
        for th in sorted(themes, key=lambda i: str(i.get("last") or ""), reverse=True):
            span = T_["now"].format(a=mmdd(th["first"])) if (th.get("last") or "") >= latest else \
                f"〔{mmdd(th['first'])}〕" if th.get("first") == th.get("last") else T_["span"].format(a=mmdd(th["first"]), b=mmdd(th["last"]))
            seg = mask_secrets(f"{th['text']}{span}")
            if len("- " + T_["theme"] + T_["sep"].join(segs + [seg])) > caps["who"] // 2 and segs:
                break
            segs.append(seg)
            ids.append(th["id"])
        who.append(("- " + T_["theme"] + T_["sep"].join(segs), ids, False))
    who += [(line(i), [i["id"]], False) for i in of("who") if i["status"] != "stable"]
    body["who"] = _fill(who, caps["who"])
    # value：原话最多展示 6 条，超出的折叠
    vals, nx = [], 0
    for i in of("value"):
        ex = i.get("kind") == "explicit"
        nx += ex
        vals.append((line(i), [i["id"]], ex and nx > 6))
    body["value"] = _fill([v for v in vals if not v[2]], caps["value"]) + (
        [(T_["fold"].format(n=sum(1 for v in vals if v[2])), [x for v in vals if v[2] for x in v[1]], "fold")] if any(v[2] for v in vals) else [])
    # boundaries：不截，只折叠；最多展示 10 条
    bnd = [(line(i), [i["id"]], True) for i in of("boundaries")]
    shown, extra = bnd[:10], bnd[10:]
    body["boundaries"] = _fill(shown, caps["boundaries"], T_["fold"])
    if extra:
        fl = [r for r in body["boundaries"] if len(r) > 2]
        prev = fl[0][1] if fl else []
        body["boundaries"] = [r for r in body["boundaries"] if len(r) == 2] + [
            (T_["fold"].format(n=len(prev) + len(extra)), prev + [x for r in extra for x in r[1]], "fold")]
    # frictions
    fr = []
    for i in sorted(of("frictions"), key=lambda i: str(i.get("last") or ""), reverse=True):
        times = T_["days"].format(n=int(i["n"])) if int(i.get("n") or 0) >= 2 else ""
        fr.append((mask_secrets(f"- {mmdd(i.get('last'))} {i['text']}{times}"), [i["id"]], False))
    body["frictions"] = _fill(fr, caps["frictions"])
    # strengthen：长期做法 + 眼下可以主动做
    focus = sorted([i for i in items if i["sec"] == "focus"], key=lambda i: str(i.get("last") or ""), reverse=True)
    # 长期做法（原话、稳定、初步，_rank 已排好）在前；「眼下可以主动做」留一条的位置（不超过三分之一），放得下几条放几条
    helps = [f for f in focus if f.get("help")][:3]
    cap_s = caps["strengthen"]

    def help_line(fs):
        return mask_secrets("- " + T_["help"] + T_["sep"].join(f["help"].rstrip("。.；;， ") for f in fs))
    reserve = min(len(help_line(helps[:1])) + 1, cap_s // 3) if helps else 0
    st = _fill([(line(i), [i["id"]], False) for i in of("strengthen")], cap_s - reserve)
    room = cap_s - sum(len(r[0]) + 1 for r in st)
    fit = [k for k in range(1, len(helps) + 1) if len(help_line(helps[:k])) + 1 <= room]
    if fit:
        st.append((help_line(helps[:fit[-1]]), [f["id"] for f in helps[:fit[-1]]], "help"))
    elif helps and room > 20:
        st.append((cut_sentence(help_line(helps[:1]), room - 1), [helps[0]["id"]], "help"))
    body["strengthen"] = st
    # where：在忙，每条自带去哪找
    wh = []
    for f in focus:
        ds = (f.get("days") or [f.get("last")])[-2:]
        extra = "".join(("；" if lang == "zh" else "; ") + f"projects/{fn}" for fn, nm in projects if nm and len(nm) >= 2 and nm.lower() in f["text"].lower())[:80]
        see = T_["see"].format(days=T_["join"].join(mmdd(d) for d in ds if d), extra=extra)
        wh.append((mask_secrets(f"- {T_['focus']}{f['text']}{see}"), [f["id"]], False))
    body["where"] = _fill(wh, caps["where"])

    if not any(body.values()):
        return T[SYNTH], []

    def assemble():
        out = ["# ALIGNMENT_SYNTHESIS.md", T_["head"], ""]
        for key, title in OptMemory.SYN:
            out.append(f"## {title}")
            out += [r[0] for r in body[key]]
            out.append("")
        return "\n".join(out).rstrip() + "\n"
    text = assemble()
    while len(text) > D("deep_total"):  # 总量兜底：从最长的一节舍最后一行（boundaries 最后才动）
        cand = [k for k in ("who", "value", "frictions", "strengthen", "where") if body[k] and body[k][-1][1] != ["@identity"]]
        k = max(cand, key=lambda k: sum(len(r[0]) for r in body[k])) if cand else ("boundaries" if body["boundaries"] else None)
        if k is None:
            break
        body[k].pop()
        text = assemble()
    lines = [[r[0], list(r[1]), key] + (["fold"] if len(r) > 2 and r[2] == "fold" else ["help"] if len(r) > 2 and r[2] == "help" else [])
             for key, _ in OptMemory.SYN for r in body[key]]
    return text, lines


def compose_context(identity, recent, cap=450):
    """USER.md 的背景由程序拼：身份一句 + 近况一句，总长 450 字。"""
    a, b = one_line(identity), one_line(recent)
    if not a and not b:
        return ""
    sep = "" if (cjk_ratio(a + b) > 0.2 or not a or not b) else " "
    return cut_sentence(mask_secrets(a + sep + b if a and b else a or b), cap)


def first_sentence(text):
    t = one_line(text)
    m = re.search(r"[。！？!?]|\.(\s|$)", t)
    return (t[:m.end()].strip(), t[m.end():].strip()) if m else (t, "")


def split_sentences(text):
    out = []
    for raw in str(text or "").split("\n"):
        raw = re.sub(r"^\s*[-*]\s*", "", raw).strip()
        if not raw:
            continue
        for s in re.split(r"(?<=[。！？；!?;])|(?<=\.)\s+", raw):
            s = s.strip()
            if len(s) >= 4:
                out.append(s)
    return out


# ==================================================================== 迁移第二步：旧文字导入（0 调用）
def import_legacy(lst, text, user_ctx, day):
    """boundaries 每行一条、who、value、strengthen 按句拆，都按推断导入（来源旧版，标〔旧版〕，被原话确认后才升为原话）；
    frictions 按行内日期导入；where 导入为「在忙」；USER.md 背景第一句作为身份。已有意思相同的就不导。返回导入的条数。"""
    n = 0

    def put(sec, t, kind="inferred", d=None):
        nonlocal n
        if FOLD_RX.match("- " + strip_line(t)) or FOLD_RX.match(one_line(t)):
            return None
        t = strip_line(t)  # 旧流程在我们渲染过的文件上改时，没改到的小节还带着小标
        t = cut_sentence(mask_secrets(one_line(t)), text_cap(t) if sec != "focus" else 120)
        if not t or looks_secret(t) or any(t == x or sim2(t, x) >= 0.8 for i in lst["items"] if i["sec"] == sec for x in [i["text"]] + (i.get("prev") or [])):
            return None
        it = new_item(lst, sec, t, d or day, kind, src="legacy")
        n += 1
        return it
    for key in ("who", "value", "strengthen"):
        for s in split_sentences(section(text, TITLES[key])):
            put(key, s)
    for l in section(text, TITLES["boundaries"]).split("\n"):  # 旧版的规矩是旧复盘写的，不是核对过的原话：按推断收，不过期（见 expire）
        if l.strip().startswith("- "):
            put("boundaries", l.strip()[2:])
    for l in section(text, TITLES["frictions"]).split("\n"):
        l = re.sub(r"^\s*-\s*", "", l).strip()
        if not l:
            continue
        m = re.match(r"^(\d{4}-\d{2}-\d{2})", l) or re.match(r"^(\d{2}-\d{2})", l)
        d = (m.group(1) if len(m.group(1)) == 10 else day[:5] + m.group(1)) if m else day
        try:
            d2(d)
        except Exception:
            d = day
        put("frictions", re.sub(r"^(\d{4}-)?\d{2}-\d{2}\s*", "", l), d=min(d, day))
    for s in split_sentences(section(text, TITLES["where"])):
        put("focus", s)
    ident, rest = first_sentence(user_ctx)
    if ident and not lst["identity"].get("text") and not looks_secret(ident):
        lst["identity"] = {"text": cut_sentence(ident, 200), "since": day}
    if rest and not lst["recent"].get("text") and not looks_secret(rest):
        lst["recent"] = {"text": cut_sentence(rest, 300), "day": day}
    return n


# ==================================================================== 手改的吸收（3.3 最后一条）
def strip_line(line):
    """渲染出来的一行去掉「- 」、小标、「见……流水」和各节的前缀，剩下条目原文。"""
    s = re.sub(r"^\s*-\s*", "", line.strip())
    s = re.sub(r"〔[^〕]*〕", "", s)
    s = re.sub(r"（见 [^）]*）\s*$|\s*\(see [^)]*\)\s*$", "", s)
    for p in PREFIXES:
        if s.startswith(p):
            s = s[len(p):]
    s = s.strip()
    if len(s) >= 2 and s[0] == "「" and s[-1] == "」":  # 原话条目渲染时包的引号
        s = s[1:-1].strip()
    return s


FOLD_RX = re.compile(r"^- (另有 \d+ 条|\d+ more)")


def is_deep_render(text):
    """这份 ALIGNMENT_SYNTHESIS.md 是不是本模块渲染的（认文件头那行小标说明）。"""
    return any(h in (text or "") for h in [TAGS[x]["head"] for x in TAGS] + list(OLD_HEADS))


def full_date(md, day):
    """小标里的 MM-DD 还原成日期：取不晚于 day 的那一年。"""
    if not md or not re.match(r"^\d{2}-\d{2}$", md):
        return None
    d = f"{day[:4]}-{md}"
    try:
        d2(d)
    except Exception:
        return None
    return d if d <= day else f"{int(day[:4]) - 1}-{md}"


def parse_tag(body, day):
    """一行（去掉「- 」之后）拆成 (正文, 种类, 天数, 首日, 最近)。"""
    m = re.search(r"〔([^〕]*)〕\s*$", body)
    tag = m.group(1).strip() if m else ""
    ds = [full_date(x, day) for x in re.findall(r"\d{2}-\d{2}", tag)]
    ds = [x for x in ds if x]
    kind, n, first, last = "inferred", 0, None, None
    if re.match(r"^(原话|quoted)", tag):
        kind, n, first = "explicit", 1 if ds else 0, ds[0] if ds else None
    elif re.match(r"^\d+ (天|days?)", tag):
        n, first = int(re.match(r"^(\d+)", tag).group(1)), ds[0] if ds else None
    elif re.match(r"^(初步|tentative)", tag):
        n, first = 1, ds[0] if ds else None
        last = first
    return strip_line(body[:m.start()] if m else body), kind, n, first, last


def import_render(lst, text, day):
    """清单丢了、文件还是本模块渲染的那份：照着渲染的格式还原回清单（0 调用）。小标去掉，指路和「眼下可以主动做」那几行跳过，
    〔原话〕的行仍是原话，〔N 天〕〔初步〕的天数和日子照小标还原。返回还原的条数。"""
    n = 0

    def put(sec, t, kind="inferred", cnt=0, first=None, last=None):
        nonlocal n
        t = cut_sentence(mask_secrets(one_line(t)), 120)
        if not t or looks_secret(t) or any(i["text"] == t for i in lst["items"] if i["sec"] == sec):
            return
        it = new_item(lst, sec, t, first or day, kind, src="reimport")
        it["n"], it["first"], it["last"] = cnt, first or day, last or first or day
        it["status"] = status_for(it, DEEPEN.get) if kind == "explicit" or cnt else "candidate"
        n += 1
    for key, title in OptMemory.SYN:
        for raw in section(text, title).split("\n"):
            l = raw.strip()
            if not l or l.startswith("<!--") or FOLD_RX.match(l):
                continue
            if key == "who" and not l.startswith("- "):
                if not lst["identity"].get("text") and not looks_secret(l):
                    lst["identity"] = {"text": cut_sentence(one_line(l), 200), "since": day}
                continue
            body = l[2:].strip() if l.startswith("- ") else l
            if any(body.startswith(TAGS[x]["theme"]) for x in TAGS):
                for seg in re.split(r"；|; ", re.sub(r"^(长期在做：|Ongoing: )", "", body)):
                    ds = [x for x in (full_date(y, day) for y in re.findall(r"\d{2}-\d{2}", seg)) if x]
                    now = bool(re.search(r"〔[^〕]*(至今|since)[^〕]*〕", seg))
                    put("theme", strip_line(seg), cnt=1, first=ds[0] if ds else None, last=day if now else (ds[-1] if ds else None))
            elif any(body.startswith(TAGS[x]["help"]) for x in TAGS):
                continue
            elif key == "where":
                ds = [x for x in (full_date(y, day) for y in re.findall(r"\d{2}-\d{2}", body)) if x]
                put("focus", strip_line(body), cnt=len(ds), first=ds[0] if ds else None, last=ds[-1] if ds else None)
            elif key == "frictions":
                m = re.match(r"^(\d{2}-\d{2})\s+(.*)$", body)
                d = full_date(m.group(1), day) if m else None
                t, _, cnt, _, _ = parse_tag(m.group(2) if m else body, day)
                put("frictions", t, cnt=max(1, cnt), first=d, last=d)
            else:
                t, kind, cnt, first, last = parse_tag(body, day)
                put(key, t, kind, cnt, first, last)
    return n


def render_history(lst):
    """最近几次渲染（和吸收过的手改）的哈希和行表，旧的在前。"""
    r = lst.get("render") or {}
    hist = [h for h in (r.get("history") or []) if isinstance(h, dict) and h.get("hash")]
    if r.get("hash") and not any(h["hash"] == r["hash"] for h in hist):
        hist.append({"hash": r["hash"], "lines": r.get("lines") or []})
    return hist


def remember_render(lst, text, lines):
    hist = [h for h in render_history(lst) if h["hash"] != sha(text)] + [{"hash": sha(text), "lines": lines}]
    lst["render"] = {"hash": sha(text), "lines": lines, "history": hist[-6:]}


def absorb_edits(lst, text, day):
    """注入文件和最近几次渲染都对不上：用户手改了。新写的行按原话收进清单（长期层；近几周、近几天的按推断，好照常过期），
    删掉的行对应的条目存档。只改了小标、或者是一份旧的渲染，不算手改，也不升原话。吸收过的文件记进历史，同一份不会吸收两次。
    返回 (新增, 存档) 条数。"""
    hist = render_history(lst)
    if not hist or not (text or "").strip():
        return 0, 0
    h = sha(text)
    if any(x["hash"] == h for x in hist):
        return 0, 0

    def done():
        r = lst.setdefault("render", {})
        r["history"] = (hist + [{"hash": h, "lines": [], "absorbed": day}])[-6:]
    if text.strip() == T[SYNTH].strip():  # 整份清回了空模板（比如开关关着时的「忘掉」）：不当成逐行删掉
        done()
        return 0, 0
    cur = {}
    for key, title in OptMemory.SYN:
        cur[key] = [l.strip() for l in section(text, title).split("\n") if l.strip() and not l.strip().startswith("<!--")]
    cur_all = {l for ls in cur.values() for l in ls}
    renders = [x for x in hist if not x.get("absorbed")]
    base = max(reversed(renders), key=lambda x: sum(1 for r in x["lines"] if r[0] in cur_all)) if renders else {"lines": []}
    rmap = base["lines"]
    rendered = {r[0] for r in rmap}
    by_id = {i["id"]: i for i in lst["items"]}
    known = {}
    for i in lst["items"]:
        for t in [i["text"]] + list(i.get("prev") or []):
            known.setdefault(t, i)
    deleted = [r for r in rmap if r[0] not in cur_all and "fold" not in r[3:]]
    added, kept = 0, set()
    for key, ls in cur.items():
        for l in ls:
            if l in rendered or FOLD_RX.match(l):
                continue
            if key == "who" and not l.startswith("- "):
                if not looks_secret(l) and one_line(l) != lst["identity"].get("text"):
                    lst["identity"] = {"text": cut_sentence(one_line(l), 200), "since": day}
                continue
            body = l[2:].strip() if l.startswith("- ") else l
            theme = any(body.startswith(TAGS[x]["theme"]) for x in TAGS)
            segs = [strip_line(s) for s in re.split(r"；|; ", body)] if theme else [strip_line(l)]
            for s in segs:
                if key == "frictions":  # 摩擦行开头是日期
                    s = re.sub(r"^(\d{4}-)?\d{2}-\d{2}\s*", "", s)
                if not s or looks_secret(s):
                    continue
                if s not in known and f"「{s}」" in known:  # 文字本身就带一对引号的推断条目
                    s = f"「{s}」"
                if s in known:  # 已有的条目（只改了小标，或者是旧的渲染）：不算手改，不升原话
                    kept.add(known[s]["id"])
                    continue
                sec = "theme" if theme else "focus" if key == "where" else "frictions" if key == "frictions" else \
                    "strengthen" if any(body.startswith(TAGS[x]["help"]) for x in TAGS) else key
                kind = "explicit" if sec in LONG else "inferred"
                it = new_item(lst, sec, cut_sentence(s, 120), day, kind, src="hand")
                add_day(it, day)
                add_ev(it, [{"d": day, "q": s, "x": kind == "explicit"}])
                known[it["text"]] = it
                added += 1
    archived = 0
    for r in deleted:
        if r[1] == ["@identity"]:
            if not any(not l.startswith("- ") for l in cur["who"]):
                lst["identity"] = {"text": "", "since": day}
            continue
        for x in r[1]:
            it = by_id.get(x)
            if it is None or x in kept:
                continue
            if "help" in r[3:]:
                it["help"] = None
            elif it["status"] != "retired":
                retire(it, "hand_deleted", day)
                archived += 1
    done()
    return added, archived


# ==================================================================== 周整理（4.2）
def apply_weekly(lst, res, day, D):
    """merge / reword / theme，最多 8 条；不能新增没有来源的观察，不能删除。返回计数。"""
    cnt = {"merged": 0, "reworded": 0, "themes": 0, "identity": 0, "rejected": 0, "why": {}, "conv": {}, "samples": []}
    by_id = {i["id"]: i for i in lst["items"]}
    res = res if isinstance(res, dict) else {}
    for op in as_items(res.get("ops"))[:8]:
        name = str(op.get("op") or "").strip().lower()
        ids = [x for x in ref_ids(op.get("ids") if op.get("ids") is not None else op.get("id"), r"(?<![a-z])[a-z]\d+(?!\d)")]
        its = [by_id[x] for x in ids if x in by_id and by_id[x]["status"] in IN_USE]
        text = clean(op.get("text"))
        if not its or len(its) != len(ids) or not text or looks_secret(text):
            _rej(cnt, "bad_ids_or_text", op)
            continue
        if name == "merge" and all(i["sec"] in ("focus", "theme") for i in its):  # 在忙并进主题：按归纳主题处理
            name = "theme"
            _conv(cnt, "merge_to_theme")
        if name == "merge":
            secs = {i["sec"] for i in its}
            quoted = [i for i in its if i.get("kind") == "explicit"]
            if len(quoted) > 1:  # 两条原话各是用户的一句话，不合并
                _rej(cnt, "merge_two_quotes", op)
                continue
            # 同一节里合并；推断条目可以在「他是怎样的人」「看重什么」「怎样帮他」之间合并（同一个洞察常常横跨这几节）
            cross_ok = not quoted and secs <= {"who", "value", "strengthen"}
            if len(its) < 2 or (len(secs) != 1 and not cross_ok):
                _rej(cnt, "merge_bad", op)
                continue
            keep = quoted[0] if quoted else sorted(its, key=lambda i: (-eff_days(i), str(i.get("first") or "")))[0]
            if not quoted and text_ok(keep["sec"], text) is not None:
                _rej(cnt, "merge_bad", op)
                continue
            if sim(text, " ".join(i.get("gloss") or i["text"] for i in its)) < D("deep_sim_revise"):  # 不能借合并添没有来源的内容
                _rej(cnt, "merge_adds", op)
                continue
            n0 = max(int(i.get("n") or 0) for i in its)
            for o in its:
                if o is keep:
                    continue
                for d in o["days"]:
                    add_day(keep, d)
                keep["soft"] = sorted((set(keep.get("soft") or []) | set(o.get("soft") or [])) - set(keep["days"]))[-60:]
                add_ev(keep, o["ev"])
                retire(o, "merged", day)
                o["merged_into"] = keep["id"]
            keep["n"] = max(int(keep.get("n") or 0), n0, len(keep["days"]))
            if keep.get("kind") != "explicit":  # 有原话的：并进原话那条，文字仍是原话
                set_text(keep, text)
            keep["cids"] = sorted(set(keep.get("cids") or []).union(*[set(o.get("cids") or []) for o in its]))[-300:]
            keep["mids"] = sorted(set(keep.get("mids") or []).union(*[set(o.get("mids") or []) for o in its]))[-300:]
            if keep["status"] != "suspended":
                set_status(keep, status_for(keep, D), day)
            cnt["merged"] += 1
        elif name == "reword":
            it = its[0]
            if it.get("kind") == "explicit":  # 原话条目只能被确认或被用户改口，周整理不改它的文字
                _rej(cnt, "reword_explicit", op)
                continue
            if len(its) != 1 or text_ok(it["sec"], text) or sim(it["text"], text) < D("deep_sim_reword") or neg_conflict(text, it["text"]):
                _rej(cnt, "reword_bad", op)
                continue
            set_text(it, text)
            cnt["reworded"] += 1
        elif name == "theme":
            if not all(i["sec"] in ("focus", "theme") for i in its) or len(text) > 2 * text_cap(text):
                _rej(cnt, "theme_bad", op)
                continue
            th = next((i for i in its if i["sec"] == "theme"), None)
            if th is None:
                th = new_item(lst, "theme", text, min(i["first"] for i in its))
                th["days"], th["n"] = [], 0
                by_id[th["id"]] = th
            set_text(th, text)
            for i in its:
                if i is th:
                    continue
                for d in i["days"]:
                    add_day(th, d)
                add_ev(th, i["ev"])
                if i["sec"] == "focus":
                    i["theme"] = th["id"]
                else:
                    retire(i, "merged", day)
                    i["merged_into"] = th["id"]
            th["first"] = min(th["days"]) if th["days"] else th["first"]
            th["status"] = status_for(th, D)
            cnt["themes"] += 1
        else:
            _rej(cnt, "bad_op", op)
    ident = clean(res.get("identity"))
    if ident:
        need = 3 if lst["identity"].get("text") else 2  # 第一次写身份：有 2 天依据的条目支持就行；改已有的仍要 3 天
        support = [i for i in lst["items"] if i["status"] in SHOWN and i["sec"] in ("who", "value", "theme")
                   and (i.get("kind") == "explicit" or eff_days(i) >= need) and share_word(ident, i["text"])]
        if looks_secret(ident) or len(ident) > (60 if cjk_ratio(ident) > 0.2 else 200) or not support:
            _rej(cnt, "identity_unsupported", {"op": "identity"})
        else:
            lst["identity"] = {"text": ident, "since": day}
            cnt["identity"] += 1
    return cnt


# ==================================================================== 接进记忆类
class DeepenMixin:
    """每晚复盘的新路径。HostMemory(DeepenMixin, OptMemory) 用；评测侧 Replay(DeepenMixin, OptMemory) 也能用。"""

    def D(self, k):
        v = self.C(k)
        return DEEPEN.get(k) if v is None else v

    def _deep_cj(self, system, user, tag):
        return cj(system, user, tag, self.cfg)

    def _deep_stat(self, k, by=1):
        self.stats[k] = self.stats.get(k, 0) + by

    # ---------------------------------------------------------------- 读写
    def deep_load(self):
        """清单；文件不存在返回 None。读坏了的留一份 .corrupt 再按不存在处理（会重新迁移）。"""
        txt = self.read(UNDERSTANDING)
        if not txt.strip():
            return None
        lst = parse_list(txt)
        if lst is None:  # 迁移进度（补建做没做完）在引擎状态里，不跟着清单丢：重新迁移时不重做补建
            self.write(CORRUPT, txt)
            self.stats["errors"].append("deepen: UNDERSTANDING.json 读不出来，已另存并重新迁移")
            try:
                os.remove(self.path(UNDERSTANDING))
            except OSError:
                pass
        return lst

    def _deep_lang(self, lst=None):
        txt = " ".join(m["text"] for m in [x for x in self.messages if x["role"] == "user"][-20:])
        if not txt.strip() and lst:
            txt = " ".join(i["text"] for i in lst["items"][-20:])
        return "zh" if (cjk_ratio(txt) > 0.2 or not txt.strip()) else "en"

    def _deep_projects(self):
        out = []
        try:
            for f in self.pages_in("projects"):
                txt = self.read(f"memory/projects/{f}")
                m = re.match(r"^# (.+)$", txt, re.M)
                out.append((f, (m.group(1) if m else f[:-3]).strip()))
        except Exception:
            pass
        return out

    @staticmethod
    def _private(m):
        """用户本人在私聊里发的：role 是 user，source 是 private。群消息、外部内容（record 时 role=external 的也记成 user，
        但 source 不是 private）都不算。评测缓存里的消息没有 source 一栏，那里只有一个用户的单人对话，按私聊算。"""
        return m is not None and m["role"] == "user" and (m.get("source") or "private") == "private"

    def _deep_explicit(self, c, by_id):
        """依据是不是「用户原话」（第 10 节）：speaker 是 user、quote 非空、类型是偏好或纠正，
        且原话在 sources 里用户本人私聊发的消息里核对得上，也不是从否定词后面截下来的（「我不喜欢表格」里截出「喜欢表格」）。
        读不到消息时按非原话处理。条目要不要置顶成原话由模型挑（pin），程序再核对这一头（pinned）。"""
        if c.get("speaker") == "observed" or c.get("kind") not in EXPLICIT_KINDS or not c.get("quote"):
            return False
        return any(self._private(by_id.get(s)) and quote_ok(c["quote"], by_id[s]["text"]) and not cut_after_negation(c["quote"], by_id[s]["text"])
                   for s in c.get("sources") or [])

    def _deep_claims(self, upto):
        """到 upto 为止（含）的条目：({日期: [用户条目]}, 被取代的条目号)。只看这一天以前的流水（补做、重放时不偷看后面的日子）。"""
        by_day, allc = {}, []
        for d in self.note_days():
            if d > upto:
                continue
            for e in self.parse_entries(self.note_rel(d), self.read(self.note_rel(d))):
                c = e["claim"]
                if c and c.get("id") and c.get("first_seen"):
                    allc.append((d, c))
        sup = {c["supersedes"] for _, c in allc if c.get("supersedes")}
        by_id = {m["id"]: m for m in self.messages}
        for d, c in allc:
            if c["id"] in sup or c.get("speaker") == "observed":
                continue
            found = [by_id[s] for s in c.get("sources") or [] if s in by_id]
            if found and not any(self._private(m) for m in found):  # 来源全是群消息、外部内容：完全不算用户的依据
                continue
            by_day.setdefault(d, []).append({"d": d, "id": c["id"], "kind": c["kind"], "salience": c["salience"], "text": c["text"],
                                             "quote": c.get("quote") or "", "sources": c.get("sources") or [],
                                             "x": self._deep_explicit(c, by_id)})
        return by_day, sup

    def _deep_events(self, d):
        """一天的事件行，按小节分组：[(小节标题, [{text, msgs}])]。「未整理」「留底」和已核实条目的小节不带。"""
        out = []
        for e in self.parse_entries(self.note_rel(d), self.read(self.note_rel(d))):
            h = e["heading"]
            if e["claim"] or h.startswith(RETAINED) or h.startswith("未整理") or "留底" in h or h.startswith("Verified extraction"):
                continue
            t = e["text"]
            m = IDS_RX.search(t)
            msgs = [x.strip() for x in re.split(r"[,，、]", m.group(1))] if m else []
            t = IDS_RX.sub("", t).strip()
            if not t:
                continue
            if out and out[-1][0] == h:
                out[-1][1].append({"text": t, "msgs": msgs})
            else:
                out.append((h, [{"text": t, "msgs": msgs}]))
        return out

    def _deep_dreams(self):
        d = self.path("dreams")
        return sorted(f for f in os.listdir(d) if re.match(r"^\d{4}-\d{2}-\d{2}\.md$", f)) if os.path.isdir(d) else []

    def _deep_day_lines(self, before, n):
        out = []
        for f in self._deep_dreams():
            if f[:10] >= before:
                continue
            m = re.search(r"^focus:[ \t]*(.+)$", self.read(f"dreams/{f}"), re.M)
            if m and m.group(1).strip():
                out.append((f[:10], m.group(1).strip()))
        return out[-n:]

    def _deep_threads(self):
        return [l for l in self.read(REPAIR).split("\n") if l.startswith("- ")]

    # ---------------------------------------------------------------- 开头和收尾
    def _deep_migrate(self, lst, synth, day, days):
        """迁移第一、二步（0 调用）：备份 + 导入。返回 (导入条数, 要写的备份)。
        - 文件是本模块渲染的（清单坏了、被删了）：照渲染格式还原，〔原话〕的仍是原话；
        - 否则是旧流程写的：有首次迁移时的备份就先从备份导，再导现在这份（意思相同的不重复）。"""
        ctx = section(self.read("USER.md"), "Context")
        if is_deep_render(synth):
            n = import_render(lst, synth, day)
            ident = lst["identity"].get("text") or ""
            rest = ctx[len(ident):].strip() if ident and ctx.startswith(ident) else first_sentence(ctx)[1]
            if rest and not lst["recent"].get("text") and not looks_secret(rest):
                lst["recent"] = {"text": cut_sentence(rest, 300), "day": day}
            return n, None
        n = 0
        legacy = self.read(LEGACY)
        if legacy.strip() and not is_deep_render(legacy):
            n += import_legacy(lst, legacy, ctx, day)
        fresh = synth.strip() and synth.strip() != T[SYNTH].strip()
        if fresh:
            n += import_legacy(lst, synth, ctx, day)
        elif not legacy.strip():
            n += import_legacy(lst, "", ctx, day)
        return n, (synth if fresh and not legacy.strip() else None)

    def _deep_begin(self, day, days, active=None):
        """读清单（不存在就迁移：备份 + 导入，0 调用）、吸收手改、记活跃日、过期。只在内存里改，收尾时才写。"""
        lst = self.deep_load()
        old = copy.deepcopy(self.kv.get("deep.migrate") or {})
        pend = {"mig": old, "backup": None, "backup_off": None, "absorbed": (0, 0), "imported": 0}
        synth = self.read(SYNTH)
        if lst is None:
            lst = empty()
            pend["imported"], pend["backup"] = self._deep_migrate(lst, synth, day, days)
            start = shift(days[0], -self.D("deep_rebuild_days"))
            # 活跃日从对话记录里补上：导入的摩擦、在忙也能照常按「其后几个活跃日」过期
            lst["active"] = sorted({m["ts"].strftime("%Y-%m-%d") for m in self.messages if m["role"] == "user"
                                    and start <= m["ts"].strftime("%Y-%m-%d") <= day})
            mig = {"v": 1, "day": day, "imported": pend["imported"], "from": start, "until": shift(days[0], -1),
                   "next": start, "calls": 0, "done": False, "skipped": [], "fails": {}}
            if old.get("rebuild_done") or (old.get("done") and old.get("from")):  # 补建已经做完过：清单丢了也不重做（记在引擎状态里）
                mig.update(done=True, rebuild_done=old.get("rebuild_done") or old.get("day"), calls=old.get("calls", 0))
            if old:
                mig["remigrated"] = int(old.get("remigrated") or 0) + 1
                mig["first_day"] = old.get("first_day") or old.get("day")
            pend["mig"] = mig
        else:
            if not old:
                pend["mig"] = {"v": 1, "day": day, "imported": 0, "done": True}
            if self.kv.get("deep.stale"):  # 开关关过、旧流程写过这份文件：先备份，新出现的内容按推断导入，不当成手改
                # 旧流程是在我们渲染的文件上改的，文件头那行说明还在，所以不能靠它认；和最近几次渲染都对不上就是被改过
                if synth.strip() and synth.strip() != T[SYNTH].strip() and not any(h["hash"] == sha(synth) for h in render_history(lst)):
                    pend["backup_off"] = (f"dreams/alignment/ALIGNMENT_SYNTHESIS.legacy-{day}.md", synth)
                    pend["imported"] = import_legacy(lst, synth, "", day)
                    ctx = section(self.read("USER.md"), "Context")
                    ident = lst["identity"].get("text") or ""
                    rest = ctx[len(ident):].strip() if ident and ctx.startswith(ident) else first_sentence(ctx)[1]
                    if rest and rest != lst["recent"].get("text") and not looks_secret(rest):
                        lst["recent"] = {"text": cut_sentence(rest, 300), "day": day}
            else:
                pend["absorbed"] = absorb_edits(lst, synth, day)
        lst["active"] = sorted(set(lst.get("active") or []) | set(days if active is None else active))[-400:]
        _, sup = self._deep_claims(day)
        pend["expired"] = expire(lst, day, self.D, sup, parse_threads(self._deep_threads()))
        return lst, pend

    def _deep_commit(self, lst, pend, day):
        """先吸收还没吸收的手改，再写清单、渲染注入文件、拼 USER 背景。

        写的顺序是先清单、后注入文件：清单里记着最近几次渲染的哈希（含这一次），所以两次写之间出了岔子、
        或者同步工具把文件换回了旧的一份，下一次都认得出是自己的渲染，不会当成手改。反过来先写文件的话，
        文件写成了而清单没写成，新渲染的每一行都会被当成用户新写的。"""
        if not self.kv.get("deep.stale"):
            pend.setdefault("absorbed_late", absorb_edits(lst, self.read(SYNTH), day))
        if pend.get("backup") and not os.path.exists(self.path(LEGACY)):
            self.write(LEGACY, pend["backup"])
        if pend.get("backup_off"):
            self.write(*pend["backup_off"])
        lang = self._deep_lang(lst)
        text, lines = render(lst, day, lang, self.D, self._deep_projects())
        long_ = [(i["id"], i["sec"], i["text"], i["status"], i.get("kind")) for i in lst["items"] if i["sec"] in LONG and i["status"] in SHOWN]
        recent = [(i["id"], i["sec"], i["text"], i["status"], i.get("last"), i.get("help")) for i in lst["items"]
                  if i["sec"] in ("theme", "frictions", "focus") and i["status"] in SHOWN]
        h1 = sha(json.dumps([long_, lst["identity"].get("text")], ensure_ascii=False))
        h2 = sha(json.dumps([recent, lst["recent"].get("text")], ensure_ascii=False))
        if h1 != lst.get("stable_hash"):
            lst["stable_rev"] = int(lst.get("stable_rev") or 0) + 1
            lst["stable_hash"] = h1
        if h2 != lst.get("recent_hash"):
            lst["recent_rev"] = int(lst.get("recent_rev") or 0) + 1
            lst["recent_hash"] = h2
        lst["updated"] = day
        remember_render(lst, text, lines)
        self.write(UNDERSTANDING, json.dumps(lst, ensure_ascii=False, indent=1) + "\n")
        self.write(SYNTH, text)
        ctx = compose_context(lst["identity"].get("text"), lst["recent"].get("text"))
        user = self.read("USER.md")
        if ctx != section(user, "Context"):  # 开着 deepen 时背景由程序拼；近况过期了也要跟着撤下
            self.write("USER.md", set_section(user, "Context", ctx))
        if pend.get("mig") is not None:
            self.kv["deep.migrate"] = pend["mig"]
        self.kv.pop("deep.stale", None)

    def refresh_deep(self, day):
        """不调模型：吸收手改、过期、转正、重新渲染。小日子并入时、把时钟往后拨时用。"""
        talked = any(m["role"] == "user" and m["ts"].strftime("%Y-%m-%d") == day for m in self.messages)
        lst, pend = self._deep_begin(day, [day], active=[day] if talked else [])
        promote(lst, day, self.D)
        self._deep_commit(lst, pend, day)
        return lst

    # ---------------------------------------------------------------- 每晚复盘（第 10 节的执行顺序）
    def nightly_deep(self, day):
        self._deep_detail = {}
        rows = [m for m in self.messages if m["ts"].strftime("%Y-%m-%d") == day]
        user_turns = sum(1 for m in rows if m["role"] == "user")
        if not user_turns:
            return
        days = [day]
        if self.C("night_merge"):  # 用户发言不多的日子不单独复盘，并入下一次（照 newmem_opt.py:834-851，语义不变）
            pend = self.kv.get("night.pending") or []
            if self.C("night_merge2"):
                total = user_turns + sum(1 for m in self.messages if m["role"] == "user" and m["ts"].strftime("%Y-%m-%d") in pend)
                if total <= self.C("night_min_turns") and len(pend) < 2:
                    self.kv["night.pending"] = pend + [day]
                    self._deep_light(day)
                    return
            elif user_turns <= self.C("night_min_turns"):
                self.kv["night.pending"] = (pend + [day])[-7:]
                self._deep_light(day)
                return
            days = pend + [day]
            self.kv["night.pending"] = []
            user_turns = sum(1 for m in self.messages if m["role"] == "user" and m["ts"].strftime("%Y-%m-%d") in days)
        self.stats["nightly_runs"] += 1
        # 1–2. 读清单、吸收手改、过期
        lst, pend = self._deep_begin(day, days)
        # 3. 编号、拼材料
        by_day, _ = self._deep_claims(day)
        claims = [c for d in days for c in by_day.get(d, [])]
        events = {d: self._deep_events(d) for d in days}
        threads = self._deep_threads()
        dreams = [f for f in self._deep_dreams() if f[:10] < day] or self._deep_dreams()
        prev_text = self.read(f"dreams/{dreams[-1]}") if dreams else ""
        material, refs = build_input(day=day, days=days, user_name=self.user_name(), lang_line=self.lang_line(), prev_dream=prev_text,
                                     day_lines=self._deep_day_lines(days[0], 6), lst=lst, threads=threads, claims=claims,
                                     events=events, D=self.D)
        # 4. 调一次模型。失败等于不变：什么都不写（暂时性失败穿过去，由调度层稍后重试）
        try:
            res = self._deep_cj(NIGHT_DEEP, material, "nightly2")
        except Exception as e:
            self.stats["errors"].append(f"nightly2: {e}")
            return
        if not isinstance(res, dict) or not clean(res.get("dream")) or res.get("ops") is None:
            # 交回的不是对象、或者缺 dream / ops：按内容原因失败处理（和模型交回坏 JSON 一样记一次失败，调度层照常重试、满次数跳过），什么都不写
            llm.FAILURES["nightly2"] = llm.FAILURES.get("nightly2", 0) + 1
            self.stats["errors"].append("nightly2: 交回的结构不对（不是对象，或者缺 dream / ops）")
            self._deep_stat("deep_bad_shape")
            return
        # 5. 逐条校验并应用
        cnt = apply_ops(lst, res.get("ops"), refs, day, self.D)
        apply_focus(lst, res.get("focus"), refs, day, self.D, cnt)
        link_threads(lst, parse_threads(threads))
        # 6. 转正、晋升
        promoted = promote(lst, day, self.D)
        rc = clean(res.get("recent"))
        if rc and not looks_secret(rc):
            lst["recent"] = {"text": cut_sentence(rc, 120 if cjk_ratio(rc) > 0.2 else 300), "day": day}
        lst["nights"] = int(lst.get("nights") or 0) + 1
        # 7. 写清单、渲染、拼 USER 背景、写复盘、留 14 篇
        self._deep_commit(lst, pend, day)
        dream = mask_secrets(str(res.get("dream")).strip()) if clean(res.get("dream")) else ""
        line = clean(res.get("day_line")) or first_sentence(dream)[0]
        line = mask_secrets(cut_sentence(line, 60 if cjk_ratio(line) > 0.2 else 160)).replace("\n", " ")
        try:
            rupture = max(0, min(user_turns, int(res.get("rupture_turns") or 0)))
        except Exception:
            rupture = 0
        self.write(f"dreams/{day}.md", f"---\neffective_date: {day}\nuser_turns: {user_turns}\nrupture_turns: {rupture}\nfocus: {line}\n---\n"
                                       f"# Dream: {day}\n\n## Dream\n{dream}\n")
        keep = self.D("deep_dream_keep")
        for f in self._deep_dreams()[:-keep]:
            try:
                os.remove(self.path(f"dreams/{f}"))
            except OSError:
                pass
        # 8. 修复线程（照 newmem_opt.py:919-924）
        rep = res.get("repaired")
        repaired = {one_line(x) for x in ([rep] if isinstance(rep, str) else rep if isinstance(rep, list) else []) if isinstance(x, str)}
        open_ = [l for l in threads if not any(r and r in l for r in repaired)]
        heads = [l for l in self.read(REPAIR).split("\n") if l.startswith("#")]
        self.write(REPAIR, "\n".join(heads) + "\n" + ("\n".join(open_) if open_ else "[]") + "\n")
        if self.C("repair_cap"):
            self.prune_repairs()
        # 9. 记计数（写法照 newmem_opt.py:889-894）
        for k in ("added", "confirmed", "revised", "replaced", "resolved", "focus", "rejected", "ignored", "soft"):
            self._deep_stat("deep_" + k, cnt[k])
        self._deep_stat("deep_runs")
        self._deep_stat("deep_promoted", promoted)
        self._deep_stat("deep_expired", pend.get("expired", 0))
        for key, part in (("deep_why", "why"), ("deep_conv", "conv")):
            agg = self.stats.setdefault(key, {})
            for k, v in cnt[part].items():
                agg[k] = agg.get(k, 0) + v
        sk = self.stats.setdefault("deep_rejected_samples", [])
        sk += cnt["samples"][:max(0, 8 - len(sk))]
        self._deep_detail = {"ops": cnt["ops"], "added": cnt["added"], "confirmed": cnt["confirmed"], "revised": cnt["revised"],
                             "replaced": cnt["replaced"], "resolved": cnt["resolved"], "focus": cnt["focus"], "rejected": cnt["rejected"],
                             "promoted": promoted, "expired": pend.get("expired", 0), "imported": pend.get("imported", 0),
                             "absorbed": list(pend.get("absorbed") or (0, 0)),
                             "pinned": cnt["pinned"], "ignored": cnt["ignored"], "soft": cnt["soft"],
                             "why": dict(cnt["why"]), "conv": dict(cnt["conv"]), "samples": cnt["samples"][:8],
                             "shadow": dict(cnt["shadow"]), "shadow_samples": cnt["shadow_samples"][:20]}
        # 迁移第三步（补建）和周整理：复盘成功后顺带做，失败只记「下次再做」，不让复盘失败
        if not (self.kv.get("deep.migrate") or {}).get("done", True):
            self._deep_detail["rebuild"] = self.rebuild_deep(day)
        if self.D("deep_weekly") is not False:
            cur = self.deep_load() or empty()
            nights = int(cur["nights"] or 0)
            tries = int(self.kv.get("deep.early_weekly") or 0)  # 提前做的次数按尝试算（失败也算），免得每晚都重试
            early = bool(self.D("deep_early_weekly")) and not cur["identity"].get("text") and nights >= self.D("deep_early_weekly_after") \
                and tries < self.D("deep_early_weekly_max") and nights < self.D("deep_weekly_every")
            if nights >= self.D("deep_weekly_every") or early:
                if early:
                    self.kv["deep.early_weekly"] = tries + 1
                self._deep_detail["weekly"] = self.weekly_deep(day, early=early)

    def _deep_light(self, day):
        """被并入、当晚不调模型的日子：也跑一遍过期和重新渲染，不花钱。"""
        lst, pend = self._deep_begin(day, [day])
        promote(lst, day, self.D)
        self._deep_commit(lst, pend, day)
        self._deep_detail = {"light": True, "expired": pend.get("expired", 0), "imported": pend.get("imported", 0)}

    # ---------------------------------------------------------------- 周整理
    def weekly_deep(self, day, early=False):
        """每 7 次复盘做一次；还没有身份一句时，第 3 晚起提前做（最多 2 次）。失败不影响当晚复盘，下次再试。返回 ok / failed / retry。"""
        lst = self.deep_load()
        if lst is None:
            return "skipped"
        cap = self.D("deep_weekly_chars")
        lst_txt = list_block(lst, self.D("deep_weekly_list_chars"), cut=self.D("deep_list_cut"))
        mem = self.read("MEMORY.md")
        prefs = section(mem, "Preferences")[:800]
        lessons = section(self.read("AGENTS.md"), "Lessons")[:600]
        proj = self.read("memory/projects/INDEX.md")
        proj = "\n".join(l for l in proj.split("\n") if l.startswith("- "))[:500]
        lines = self._deep_day_lines(shift(day, 1), 7)
        material = "\n\n".join(p for p in [self.lang_line(), f"日期：{day}。用户的称呼：{self.user_name() or '未知'}",
                                           "理解清单（编号 | 状态 | 内容 | 依据天数 · 最近一次）：\n" + lst_txt,
                                           f"现有身份：{lst['identity'].get('text') or '（空）'}",
                                           f"MEMORY.md 的 Preferences：\n{prefs or '（空）'}",
                                           f"AGENTS.md 的教训：\n{lessons or '（空）'}",
                                           f"项目索引：\n{proj or '（空）'}",
                                           "最近 7 天的主题：\n" + ("\n".join(f"- {mmdd(d)}：{t}" for d, t in lines) or "（没有）")] if p)[:cap + 2000]
        try:
            res = self._deep_cj(WEEKLY, material, "weekly")
        except ModelTransientError as e:
            self.stats["errors"].append(f"weekly: {e}")
            return "retry"
        except Exception as e:
            self.stats["errors"].append(f"weekly: {e}")
            self._deep_stat("deep_weekly_fail")
            return "failed"
        cnt = apply_weekly(lst, res, day, self.D)
        lst["nights"] = 0
        promote(lst, day, self.D)
        self._deep_commit(lst, {"mig": None}, day)
        self._deep_stat("deep_weekly_runs")
        return {"merged": cnt["merged"], "reworded": cnt["reworded"], "themes": cnt["themes"], "identity": cnt["identity"],
                "rejected": cnt["rejected"], "why": dict(cnt["why"])}

    # ---------------------------------------------------------------- 迁移第三步：补建
    def rebuild_deep(self, day):
        """取最近 90 天里用户亲口说的偏好、纠正、事实条目，每 14 天一批，每批 1 次调用，接着上一批的清单做；
        封顶 8 次。这 8 次数的是真正发出去的请求（含 JSON 坏了的重发，按 llm.CALLS 数），每一次也都计入每天的调用上限。
        进度记在引擎状态里，可重复执行。一批因为内容原因失败，留到下一晚再试一次，还不行才跳过并记下来。
        暂时性失败（含每天上限）只记「下次再做」。没有可用模型时什么都不做。"""
        mig = copy.deepcopy(self.kv.get("deep.migrate") or {})
        if not mig or mig.get("done", True):
            return None
        if llm.bound() is None:
            return {"calls": 0, "waiting": "no_model"}
        lst = self.deep_load()
        if lst is None:
            return None
        mig.setdefault("skipped", [])
        mig.setdefault("fails", {})
        by_day, _ = self._deep_claims(mig["until"])
        days = sorted(d for d in by_day if mig["next"] <= d <= mig["until"])
        calls0, out = mig.get("calls", 0), {"calls": 0, "added": 0, "confirmed": 0, "rejected": 0}
        cap = self.D("deep_rebuild_max_calls")
        waiting = False
        while days and mig["calls"] < cap:
            start = days[0]
            end = shift(start, self.D("deep_rebuild_chunk") - 1)
            chunk = [d for d in days if d <= end]
            claims = [c for d in chunk for c in by_day[d] if c["kind"] in ("preference", "correction", "fact")]
            refs, lines, size = {}, [], 0
            for d in chunk:
                head = f"## {d}"
                for c in claims:
                    if c["d"] != d:
                        continue
                    k = f"c{len(refs) + 1}"
                    ln = _claim_line(k, c)
                    if size + len(ln) > self.D("deep_rebuild_chars"):
                        break
                    if head:
                        lines.append(head)
                        head = None
                    lines.append(ln)
                    size += len(ln) + 1
                    refs[k] = claim_ref(d, c)
            rest = [d for d in days if d > end]
            if not refs:
                mig["next"] = shift(end, 1)
                days = rest
                continue
            material = "\n\n".join(p for p in [self.lang_line(),
                                               "理解清单（编号 | 状态 | 内容 | 依据天数 · 最近一次）：\n"
                                               + list_block(lst, self.D("deep_list_chars"), focus=False, secs=REBUILD_SECS),
                                               f"用户亲口说过的记忆条目（{chunk[0]} 至 {chunk[-1]}；编号 [类型|重要度|可置顶] 正文｜原话）：\n" + "\n".join(lines)] if p)
            n0 = llm.CALLS.get("rebuild", 0)
            try:
                res = self._deep_cj(REBUILD, material, "rebuild")
            except ModelTransientError as e:  # 下次再做：进度不动
                mig["calls"] += llm.CALLS.get("rebuild", 0) - n0
                self.stats["errors"].append(f"rebuild: {e}")
                out["waiting"] = getattr(e, "kind", "transient")
                waiting = True
                break
            except Exception as e:  # 内容原因
                self.stats["errors"].append(f"rebuild: {e}")
                res = None
            mig["calls"] += max(1, llm.CALLS.get("rebuild", 0) - n0)
            if not isinstance(res, dict) or res.get("ops") is None:
                tries = mig["fails"].get(start, 0) + 1
                mig["fails"][start] = tries
                if tries < 2:  # 第一次失败：这一批留到下一晚再试
                    out["retry"] = start
                    waiting = True
                    break
                mig["skipped"].append({"from": start, "to": chunk[-1], "day": day})  # 第二次还不行：跳过并记下
                mig["fails"].pop(start, None)
            else:
                cnt = apply_ops(lst, res.get("ops"), refs, day, self.D, rebuild=True)
                for k in ("added", "confirmed", "rejected"):
                    out[k] += cnt[k]
                out["pinned"] = out.get("pinned", 0) + cnt["pinned"]
                for part in ("why", "conv", "shadow"):
                    for k, v in cnt[part].items():
                        out.setdefault(part, {})[k] = out.get(part, {}).get(k, 0) + v
                out["shadow_samples"] = (out.get("shadow_samples") or []) + cnt["shadow_samples"][:20 - len(out.get("shadow_samples") or [])]
                mig["fails"].pop(start, None)
            mig["next"] = shift(end, 1)
            days = rest
        if not waiting and (not days or mig["calls"] >= cap):
            mig["done"] = True
            mig["rebuild_done"] = day
        out["calls"] = mig["calls"] - calls0
        promote(lst, day, self.D)
        self._deep_commit(lst, {"mig": mig}, day)
        self._deep_stat("deep_rebuild_calls", out["calls"])
        return out

    # ---------------------------------------------------------------- 忘掉：定点清除
    @staticmethod
    def _forget_touch(same, quotes):
        qs = [re.sub(r"\s", "", q)[:20] for q in quotes if q]

        def touched(t):
            t = t or ""
            tt = re.sub(r"\s", "", t)
            return bool(t) and (same(t) >= 0.6 or any(q and (q in tt or (len(tt) >= 6 and tt[:20] in q)) for q in qs))
        return touched

    def deep_scrub(self, same, quotes=()):
        """迁移会从这些文件里导入：旧版备份里相关的行删掉，读坏了另存的清单直接删掉（读不出来，没法定点清）。"""
        touched = self._forget_touch(same, quotes)
        d = self.path("dreams/alignment")
        for f in (os.listdir(d) if os.path.isdir(d) else []):
            if LEGACY_RX.match(f):
                rel = f"dreams/alignment/{f}"
                txt = self.read(rel)
                self.write(rel, "\n".join(l for l in txt.split("\n") if not touched(l)))
        if os.path.exists(self.path(CORRUPT)):
            os.remove(self.path(CORRUPT))

    def deep_forget(self, doomed, hide, same, quotes=(), render_file=True):
        """依据的条目号、消息号、文字相关度三路匹配，拿不准就删；先把还没吸收的手改收进清单，再重新渲染。返回删掉的条数。"""
        lst = self.deep_load()
        if lst is None:
            return 0
        doomed, hide = set(doomed or ()), set(hide or ())
        touched = self._forget_touch(same, quotes)
        day = self.day() if self.now else (lst.get("updated") or datetime.now().strftime("%Y-%m-%d"))
        if render_file and not self.kv.get("deep.stale"):
            absorb_edits(lst, self.read(SYNTH), day)

        def hit(it):
            if set(it.get("cids") or []) & doomed or set(it.get("mids") or []) & hide:
                return True
            for e in it.get("ev") or []:
                if (e.get("claim") and e["claim"] in doomed) or set(e.get("msg") or []) & hide or touched(e.get("q")):
                    return True
            if it.get("pin") and it["pin"] in doomed:
                return True
            return touched(it.get("text")) or touched(it.get("help")) or touched(it.get("gloss")) or any(touched(x) for x in it.get("prev") or [])
        before = len(lst["items"])
        gone = {i["id"] for i in lst["items"] if hit(i)}
        lst["items"] = [i for i in lst["items"] if i["id"] not in gone]
        removed = before - len(lst["items"])
        # 渲染历史只留哈希（认得出以前的渲染，换回旧文件也不会当成手改），涉及被忘内容的行删掉
        r = lst.setdefault("render", {})
        for h in [r] + list(r.get("history") or []):
            h["lines"] = [x for x in h.get("lines") or [] if not touched(x[0]) and not (set(x[1]) & gone)]
        for k in ("identity", "recent"):
            if touched(lst[k].get("text")):
                lst[k] = {"text": "", "since": None} if k == "identity" else {"text": "", "day": None}
        self.deep_scrub(same, quotes)
        if render_file:
            self._deep_commit(lst, {"mig": None}, day)
        else:
            lst["render"] = {"hash": "", "lines": [], "history": []}
            self.write(UNDERSTANDING, json.dumps(lst, ensure_ascii=False, indent=1) + "\n")
        return removed

    # ---------------------------------------------------------------- 只读接口（3.7）
    def deep_view(self, now):
        lst = parse_list(self.read(UNDERSTANDING)) or empty()
        day = now.strftime("%Y-%m-%d")
        tmp = copy.deepcopy(lst)
        _, sup = self._deep_claims(day)
        expire(tmp, day, self.D, sup)

        def q(it):
            return next((e.get("q") for e in it.get("ev") or [] if e.get("x")), None)
        shown = [i for i in tmp["items"] if i["status"] in SHOWN]
        return {"enabled": bool(self.C("deepen")), "day": day, "updated": tmp.get("updated"),
                "stable_rev": tmp.get("stable_rev", 0), "recent_rev": tmp.get("recent_rev", 0),
                "identity": tmp["identity"].get("text") or "", "recent_context": tmp["recent"].get("text") or "",
                "stable": [{"id": i["id"], "sec": i["sec"], "text": i["text"], "status": i["status"], "explicit": i.get("kind") == "explicit",
                            "first": i.get("first"), "last": i.get("last"), "days": int(i.get("n") or 0), "quote": q(i)}
                           for i in sorted(shown, key=_rank) if i["sec"] in LONG],
                "recent_weeks": [{"id": i["id"], "kind": "theme" if i["sec"] == "theme" else "friction", "text": i["text"],
                                  "first": i.get("first"), "last": i.get("last"), "days": int(i.get("n") or 0)}
                                 for i in shown if i["sec"] in ("theme", "frictions")],
                "recent_days": [{"id": i["id"], "text": i["text"], "status": i["status"], "help": i.get("help"),
                                 "first": i.get("first"), "last": i.get("last"), "days": int(i.get("n") or 0)}
                                for i in sorted(shown, key=lambda i: str(i.get("last") or ""), reverse=True) if i["sec"] == "focus"],
                "counts": counts(tmp)}
