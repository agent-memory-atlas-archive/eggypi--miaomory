"""理解逐步加深（src/miaomory/deepen.py，docs/plans/deepen-understanding.md 6.1）的单元测试。假模型，不联网。

纯函数（apply_ops、promote、expire、render…）直接测；接进引擎的部分沿用 test_engine 的 make()：
记账用下面的 book_script 造出想要的条目（「【preference|high】……」这样开头的用户消息会变成一条带原话的条目），
复盘用各个测试自己的脚本。
"""
import copy
import json
import os
import re
import unittest
from datetime import datetime, timedelta

from tests.support import fake_brain
from tests.unit.test_engine import make, turn

from miaomory import deepen as dp
from miaomory.config import DEEPEN, R12A, HostOptions, engine_flags
from miaomory.core import llm
from miaomory.core.newmem import section
from miaomory.core.newmem_opt import OptMemory
from miaomory.model import ModelContentError, ModelTransientError

D = DEEPEN.get
SYN_P = "dreams/alignment/ALIGNMENT_SYNTHESIS.md"
LIST_P = "dreams/alignment/UNDERSTANDING.json"
MARK = re.compile(r"^【(\w+)\|(\w+)】(.+)$")


def day_str(i):
    return (datetime(2026, 11, 1) + timedelta(days=i)).strftime("%Y-%m-%d")


def ref(d, text, claim=None, x=False, sal="medium", kind="preference", msgs=(), pin_ok=None):
    return {"d": d, "claim": claim, "msg": list(msgs), "q": text, "quote": text if claim else "", "x": x,
            "pin_ok": x if pin_ok is None else pin_ok, "sal": sal, "ckind": kind, "full": text}


def book_script(user):
    """记账：每条用户消息一行流水；「【kind|salience】正文」开头的消息再出一条带原话的条目。"""
    msgs = [m for m in fake_brain._messages(user) if m["role"] == "user"]
    lines, claims = [], []
    for m in msgs:
        lines.append({"t": f"{m['when'][11:]} 用户说{m['text'][:40]}", "src": [m["id"]]})
        k = MARK.match(m["text"])
        if k:
            claims.append({"kind": k.group(1), "salience": k.group(2), "speaker": "user", "claim_text": "用户" + k.group(3)[:60],
                           "quote": k.group(3)[:60], "sources": [m["id"]], "keywords": ["偏好"]})
    return {"note": {"title": "对话", "lines": lines}, "claims": claims}


def claims_in(user):
    return fake_brain.CLAIM_LINE.findall(user)


def events_in(user):
    return fake_brain.EVENT_LINE.findall(user.split("今天的流水（按小节；编号 时间 事件）：\n")[-1])


def deep_engine(nightly=None, weekly=None, rebuild=None, **opts):
    """deepen 打开的引擎。nightly(user, n) 返回复盘的回答（None 用假大脑的）。"""
    def script(task, system, user, n):
        if task == "book":
            return book_script(user)
        if task == "nightly2" and nightly:
            return nightly(user, n)
        if task == "weekly" and weekly:
            return weekly(user, n)
        if task == "rebuild" and rebuild:
            return rebuild(user, n)
        return None
    return make(script, deepen=True, **opts)


def live_day(e, d, texts, extra=7):
    """一天的对话：给的几句加上闲聊，凑够不并入的轮数（night_min_turns=6），然后推进到 23:31。"""
    t0 = datetime.fromisoformat(d + "T09:00:00")
    allt = list(texts) + [f"随便聊第{i}句" for i in range(max(0, extra - len(texts)))]
    for i, x in enumerate(allt):
        turn(e, "s", f"{d}-{i}", t0 + timedelta(minutes=2 * i), x)
    return e.advance(datetime.fromisoformat(d + "T23:31:00"))


def read(e, rel):
    p = os.path.join(e.root, rel)
    return open(p, encoding="utf-8").read() if os.path.exists(p) else ""


def ulist(e):
    return json.loads(read(e, LIST_P))


def base_list(*items):
    lst = dp.empty()
    for sec, text, kind, days in items:
        it = dp.new_item(lst, sec, text, days[0] if days else day_str(0), kind)
        for d in days:
            dp.add_day(it, d)
        it["status"] = dp.status_for(it, D)
    return lst


# ==================================================================== 1. 开关关着
class Off(unittest.TestCase):
    def test_off_is_reference_path(self):
        e, fm = make()
        live_day(e, "2026-11-21", ["今天说一句话。"])
        nights = [c for c in fm.calls if c[0] in ("nightly", "nightly2")]
        self.assertEqual([c[0] for c in nights], ["nightly"])
        self.assertEqual(nights[0][1], OptMemory.NIGHT2)
        self.assertFalse(os.path.exists(os.path.join(e.root, LIST_P)))
        self.assertNotIn("understanding", e.status())

    def test_flags(self):
        off = engine_flags(HostOptions())
        self.assertEqual(off, {**R12A, "flush_before_nightly": True})
        on = engine_flags(HostOptions(deepen=True, deepen_weekly=False))
        self.assertTrue(on["deepen"])
        self.assertFalse(on["deep_weekly"])
        self.assertEqual(on["deep_events"], 6000)
        self.assertEqual(engine_flags(HostOptions(deepen=True, engine_overrides={"deep_events": 10}))["deep_events"], 10)


# ==================================================================== 2. 输入：看全天、按小节均匀取
class Input(unittest.TestCase):
    def _big_note(self, e, d, sections=12, per=22, tag="甲"):
        body = [f"# {d}"]
        for s in range(sections):
            body.append(f"\n## 小节{tag}{s:02d}")
            for i in range(per):
                body.append(f"- {9 + s % 12:02d}:{i:02d} 第{s}节第{i}行的事件{tag}，" + "细节" * 20 + f"（m{s * 100 + i}）")
        body.append("\n## 未整理")
        body.append("- 10:00（未整理）用户：不该出现的未整理行（m9999）")
        body.append("\n## 索引卡整理留底 — 10:00")
        body.append("- 不该出现的留底行")
        body.append("\n## Verified extraction — 10:00 (run book_1000)\n")
        kinds = ["preference", "correction", "fact", "event"] * 3
        for i, k in enumerate(kinds):
            body.append(f"- [{k}|{'high' if i % 2 else 'medium'}] 条目{tag}{i}：" + "用户说过的内容" * 4)
            body.append(f"  - claim: {tag}{format(i, '031x')}")
            body.append(f"  - quote: \"条目{tag}{i}的原话\"")
            body.append(f"  - sources: message:m{9000 + i}")
            body.append("  - speaker: user")
            body.append(f"  - first_seen: {d}T10:00:00")
        p = os.path.join(e.root, "memory", "daily", f"{d}.md")
        os.makedirs(os.path.dirname(p), exist_ok=True)
        open(p, "w", encoding="utf-8").write("\n".join(body) + "\n")
        return len("\n".join(body))

    def _material(self, e, days):
        mem = e._memory(datetime.fromisoformat(days[-1] + "T23:30:00"))
        by_day, _ = mem._deep_claims(days[-1])
        claims = [c for d in days for c in by_day.get(d, [])]
        events = {d: mem._deep_events(d) for d in days}
        return dp.build_input(day=days[-1], days=days, user_name="小明", lang_line="", prev_dream="", day_lines=[], lst=dp.empty(),
                              threads=[], claims=claims, events=events, D=mem.D)

    def test_whole_day_balanced(self):
        e, _ = make(deepen=True)
        size = self._big_note(e, "2026-11-21")
        self.assertGreater(size, 17000)
        text, refs = self._material(e, ["2026-11-21"])
        ev = text.split("今天的流水（按小节；编号 时间 事件）：\n")[1]
        self.assertLessEqual(len(ev), D("deep_events"))
        for s in range(12):  # 每个小节都有行，上午的不丢
            self.assertRegex(ev, rf"## 小节甲{s:02d}\ne\d+ ")
        self.assertNotIn("未整理", ev)
        self.assertNotIn("留底", ev)
        cl = text.split("今天的记忆条目（编号 [类型|重要度|可置顶] 正文｜原话）：\n")[1].split("\n\n")[0]
        self.assertEqual(len(re.findall(r"\[(preference|correction)\|", cl)), 6)  # 偏好和纠正全在
        self.assertTrue(all(k in refs for k in ("c1", "e1")))
        self.assertNotIn("（m", refs["e1"]["q"])  # 事件行尾的消息编号挪进了依据
        self.assertTrue(refs["e1"]["msg"])

    def test_merged_days_split_budget(self):
        e, _ = make(deepen=True)
        self._big_note(e, "2026-11-20", tag="甲")
        self._big_note(e, "2026-11-21", tag="乙")
        text, _ = self._material(e, ["2026-11-20", "2026-11-21"])
        ev = text.split("今天的流水（按小节；编号 时间 事件）：\n")[1]
        self.assertLessEqual(len(ev), D("deep_events"))
        a, b = ev.split("【2026-11-21】")
        self.assertIn("【2026-11-20】", a)
        for part in (a, b):
            self.assertGreater(len(part), D("deep_events") * 0.35)
        self.assertIn("今晚并入了", text)

    def test_small_day_fully_included(self):
        secs = [("早上", [{"text": "08:00 起床", "msgs": []}]), ("晚上", [{"text": "22:00 睡觉", "msgs": []}])]
        self.assertEqual(dp.fit_sections(secs, 6000), secs)


# ==================================================================== 3. 操作校验
class Validation(unittest.TestCase):
    def setUp(self):
        self.d = day_str(10)
        self.lst = base_list(("value", "用户看重内容准确", "inferred", [day_str(1), day_str(2), day_str(3)]))
        self.refs = {"c1": ref(self.d, "用户要求内容准确，不能出错", claim="a" * 32, x=True, sal="high"),
                     "c2": ref(self.d, "用户提到一个事实", claim="b" * 32, kind="fact"),
                     "e1": ref(self.d, "09:00 用户在改文章，要求准确")}

    def test_rejections_counted(self):
        before = copy.deepcopy(self.lst["items"])
        ops = [{"op": "confirm", "id": "v99", "ev": ["c1"]},
               {"op": "confirm", "id": "v1", "ev": []},
               {"op": "confirm", "id": "v1", "ev": ["c9"]},
               {"op": "add", "sec": "boundaries", "text": "回复一律用中文", "ev": ["e1"]},
               {"op": "add", "sec": "value", "text": "用户的密码是 abc12345", "ev": ["c1"]},
               {"op": "add", "sec": "who", "text": "用户在 2026 年开始做设计", "ev": ["c2"]},
               {"op": "add", "sec": "nonsense", "text": "随便", "ev": ["c2"]},
               {"op": "delete", "id": "v1", "ev": ["c1"]}]
        ops += [{"op": "confirm", "id": "v99", "ev": ["c1"]}] * 6  # 凑到 14 条，超过每晚 12 条的上限
        cnt = dp.apply_ops(self.lst, ops, self.refs, self.d, D)
        w = cnt["why"]
        self.assertEqual(w["no_item"], 1 + 4)
        self.assertEqual(w["no_ev"], 1)
        self.assertEqual(w["bad_ev"], 1)
        self.assertEqual(w["not_user_words"], 1)
        self.assertEqual(w["secret"], 1)
        self.assertEqual(w["has_number"], 1)
        self.assertEqual(w["bad_sec"], 1)
        self.assertEqual(w["bad_op"], 1)
        self.assertEqual(w["over_cap"], 2)
        self.assertEqual(cnt["rejected"], 14)
        self.assertEqual(self.lst["items"], before)  # 全被丢弃：清单一字不变

    def test_shape_drift(self):
        """弱模型的输出：ops 是字符串、单个对象、编号写成 "[C1]"，都兜得住；乱写的丢弃。"""
        for ops in ('[{"op":"confirm","id":"v1","ev":"[C1]"}]', {"op": "confirm", "id": "V1", "ev": "c1, e1"},
                    {"ops": [{"op": "confirm", "id": "v1", "ev": ["c1"]}]}):
            lst = copy.deepcopy(self.lst)
            cnt = dp.apply_ops(lst, ops, self.refs, self.d, D)
            self.assertEqual(cnt["confirmed"], 1, ops)
            self.assertIn(self.d, lst["items"][0]["days"])
        for junk in ("无", 3, None, ["c1"], [[{"op": "confirm"}]], {"foo": "bar"}):
            lst = copy.deepcopy(self.lst)
            dp.apply_ops(lst, junk, self.refs, self.d, D)
            self.assertEqual(lst["items"], self.lst["items"], junk)

    def test_no_overlap_confirm_rejected(self):
        """依据和条目一个共同实词都没有：不丢，只算半天（两次抵一天）；同一条一晚最多半天。"""
        n0 = self.lst["items"][0]["n"]
        cnt = dp.apply_ops(self.lst, [{"op": "confirm", "id": "v1", "ev": ["c2"]}, {"op": "confirm", "id": "v1", "ev": ["c2"]}], self.refs, self.d, D)
        it = self.lst["items"][0]
        self.assertEqual((cnt["soft"], cnt["confirmed"], cnt["why"]), (1, 0, {"no_overlap": 1}))
        self.assertEqual((it["n"], it["soft"]), (n0, [self.d]))
        self.assertEqual(dp.eff_days(it), n0)
        it["soft"] = [day_str(1), day_str(2)]
        self.assertEqual(dp.eff_days(it), n0 + 1)

    def test_add_duplicate_becomes_confirm(self):
        cnt = dp.apply_ops(self.lst, [{"op": "add", "sec": "value", "text": "用户看重内容准确。", "ev": ["c1"]}], self.refs, self.d, D)
        self.assertEqual((cnt["added"], cnt["confirmed"]), (0, 1))
        self.assertEqual(len(self.lst["items"]), 1)
        self.assertEqual(self.lst["items"][0]["n"], 4)

    def test_add_cap_per_section(self):
        ops = [{"op": "add", "sec": "strengthen", "text": t, "ev": ["e1"]} for t in ("先给结论再给细节", "改文章前先列提纲", "交付前自己核对一遍")]
        cnt = dp.apply_ops(self.lst, ops, self.refs, self.d, D)
        self.assertEqual(cnt["added"], 2)
        self.assertEqual(cnt["why"], {"add_cap": 1})


# ==================================================================== 4. 累积
class Accumulate(unittest.TestCase):
    def test_three_days_to_stable(self):
        lst = dp.empty()
        r = lambda d: {"c1": ref(d, "用户喜欢先听结论", claim=d.replace("-", "") + "0" * 24)}
        dp.apply_ops(lst, [{"op": "add", "sec": "value", "text": "用户喜欢先听结论", "ev": ["c1"]}], r(day_str(1)), day_str(1), D)
        it = lst["items"][0]
        self.assertEqual(it["status"], "candidate")
        for _ in range(3):  # 同一天确认三次仍算 1 天
            dp.apply_ops(lst, [{"op": "confirm", "id": "v1", "ev": ["c1"]}], r(day_str(2)), day_str(2), D)
        dp.promote(lst, day_str(2), D)
        self.assertEqual((it["n"], it["status"]), (2, "candidate"))
        dp.apply_ops(lst, [{"op": "confirm", "id": "v1", "ev": ["c1"]}] * 3, r(day_str(3)), day_str(3), D)
        self.assertEqual(dp.promote(lst, day_str(3), D), 1)
        self.assertEqual((it["n"], it["status"]), (3, "stable"))

    def test_merged_day_counts_entry_date(self):
        lst = base_list(("value", "用户喜欢先听结论", "inferred", [day_str(1)]))
        refs = {"c1": ref(day_str(4), "用户说先听结论"), "c2": ref(day_str(5), "用户又说先听结论")}
        dp.apply_ops(lst, [{"op": "confirm", "id": "v1", "ev": ["c1"]}], refs, day_str(5), D)
        self.assertEqual(lst["items"][0]["days"], [day_str(1), day_str(4)])  # 按条目自己的日期，不按复盘那天
        dp.apply_ops(lst, [{"op": "confirm", "id": "v1", "ev": ["c1", "c2"]}], refs, day_str(5), D)
        self.assertEqual(lst["items"][0]["days"], [day_str(1), day_str(4)])  # 同一晚第二次调用：不再加天
        dp.apply_ops(lst, [{"op": "confirm", "id": "v1", "ev": ["c1", "c2"]}], refs, day_str(6), D)
        self.assertEqual(lst["items"][0]["days"], [day_str(1), day_str(4), day_str(5)])
        lst2 = base_list(("value", "用户喜欢先听结论", "inferred", [day_str(1)]))
        dp.apply_ops(lst2, [{"op": "confirm", "id": "v1", "ev": ["c1", "c2"]}], refs, day_str(5), D)
        self.assertEqual(lst2["items"][0]["n"], 2)  # 一晚最多加 1 天

    def test_rebuild_counts_all_days(self):
        lst = dp.empty()
        refs = {f"c{i}": ref(day_str(i), "用户喜欢先听结论", claim=f"{i:032x}") for i in range(1, 4)}
        dp.apply_ops(lst, [{"op": "add", "sec": "value", "text": "用户喜欢先听结论", "ev": ["c1", "c2", "c3"]}], refs, day_str(9), D, rebuild=True)
        self.assertEqual((lst["items"][0]["n"], lst["items"][0]["status"]), (3, "stable"))


# ==================================================================== 5. 一天改不动价值观
class OneDayCannotFlip(unittest.TestCase):
    def test_values_hold(self):
        texts = ["用户看重内容准确", "用户重视表达清楚", "用户在意篇幅精炼"]
        lst = dp.empty()
        for i in range(10):
            d = day_str(i)
            refs = {f"c{k + 1}": ref(d, t + "，今天又提到", claim=f"{i:02d}{k:030x}") for k, t in enumerate(texts)}
            if i == 0:
                ops = [{"op": "add", "sec": "value", "text": t, "ev": [f"c{k + 1}"]} for k, t in enumerate(texts[:2])]
                dp.apply_ops(lst, ops, refs, d, D)
            elif i == 1:
                dp.apply_ops(lst, [{"op": "add", "sec": "value", "text": texts[2], "ev": ["c3"]}], refs, d, D)
            else:
                dp.apply_ops(lst, [{"op": "confirm", "id": f"v{k + 1}", "ev": [f"c{k + 1}"]} for k in range(3)], refs, d, D)
            lst["active"].append(d)
            dp.promote(lst, d, D)
        before, _ = dp.render(lst, day_str(9), "zh", D)
        old = [l for l in section(before, "User value").split("\n") if l]
        self.assertEqual(len(old), 3)
        self.assertTrue(all("天 · 11-0" in l for l in old))
        d = day_str(10)
        theme = "用户今天最在乎发布会海报的配色"
        refs = {"c1": ref(d, theme), "e1": ref(d, "10:00 用户在挑发布会海报的配色")}
        ops = [{"op": "revise", "id": f"v{k + 1}", "text": theme, "ev": ["e1"]} for k in range(3)]
        ops += [{"op": "add", "sec": "value", "text": t, "ev": ["c1"]} for t in ("用户最看重海报配色", "用户在意发布会的排期", "用户喜欢蓝色调")]
        dp.apply_ops(lst, ops, refs, d, D)
        lst["active"].append(d)
        dp.promote(lst, d, D)
        after, _ = dp.render(lst, d, "zh", D)
        new = [l for l in section(after, "User value").split("\n") if l]
        for l in old:
            self.assertIn(l, new)  # 稳定条目的渲染一字不变
        self.assertLessEqual(len(new) - len(old), 2)
        self.assertTrue(all("〔初步" in l for l in new if l not in old))


# ==================================================================== 6. 原话保护
class Explicit(unittest.TestCase):
    def setUp(self):
        self.d = day_str(10)
        self.lst = base_list(("value", "用户把隐私放在第一位", "explicit", [day_str(5)]))
        self.refs = {"c1": ref(self.d, "隐私还是第一位，但群内可以共享", claim="c" * 32, x=True, sal="high"),
                     "e1": ref(self.d, "10:00 用户说隐私可以放宽")}

    def test_revise_and_resolve_refused(self):
        dp.apply_ops(self.lst, [{"op": "revise", "id": "v1", "text": "用户把隐私放在第一位，群内可共享", "ev": ["c1"]},
                                {"op": "resolve", "id": "v1", "ev": ["c1"]}], self.refs, self.d, D)
        v1 = self.lst["items"][0]
        self.assertEqual((v1["text"], v1["kind"], v1["status"]), ("用户把隐私放在第一位", "explicit", "stable"))

    def test_replace_needs_user_words(self):
        cnt = dp.apply_ops(self.lst, [{"op": "replace", "id": "v1", "text": "用户允许群内共享", "ev": ["e1"]}], self.refs, self.d, D)
        self.assertEqual(cnt["why"], {"not_user_words": 1})
        self.assertEqual(self.lst["items"][0]["status"], "stable")
        # 用户的话、但没置顶：原话条目只能被新的原话取代，新说法按推断收下，旧的不动
        cnt = dp.apply_ops(self.lst, [{"op": "replace", "id": "v1", "text": "用户认为隐私还是第一位，但群内可以共享", "ev": ["c1"]}], self.refs, self.d, D)
        self.assertEqual((cnt["replaced"], cnt["conv"]), (0, {"replace_to_add": 1}))
        self.assertEqual([(i["kind"], i["status"]) for i in self.lst["items"]], [("explicit", "stable"), ("inferred", "candidate")])
        self.lst["items"].pop()
        cnt = dp.apply_ops(self.lst, [{"op": "replace", "id": "v1", "text": "用户认为隐私还是第一位，但群内可以共享", "ev": ["c1"], "pin": "c1"}],
                           self.refs, day_str(11), D)
        self.assertEqual(cnt["replaced"], 1)
        old, nu = self.lst["items"]
        self.assertEqual((old["status"], old["replaced_by"]), ("retired", nu["id"]))
        self.assertEqual((nu["kind"], nu["status"], nu["text"]), ("explicit", "stable", "隐私还是第一位，但群内可以共享"))
        self.assertEqual(nu["gloss"], "用户认为隐私还是第一位，但群内可以共享")

    def test_no_time_expiry(self):
        """两个不同的日子说过的原话、用户手写的原话不过期；只说过一次的，很久不再出现收进休眠（不删），再确认就回来。"""
        lst = base_list(("value", "隐私是第一位的", "explicit", [day_str(5)]), ("value", "我喜欢先听结论", "explicit", [day_str(5), day_str(8)]),
                        ("boundaries", "周报一律用表格", "explicit", [day_str(5)]))
        lst["items"][2]["src"] = "hand"
        lst["active"] = [day_str(i) for i in range(5, 200)]
        dp.expire(lst, day_str(60), D)
        self.assertEqual([i["status"] for i in lst["items"]], ["stable"] * 3)
        dp.expire(lst, day_str(199), D)
        self.assertEqual([i["status"] for i in lst["items"]], ["dormant", "stable", "stable"])
        self.assertEqual(len(lst["items"]), 3)
        dp.apply_ops(lst, [{"op": "add", "sec": "value", "text": "隐私第一", "ev": ["c1"], "pin": "c1"}],
                     {"c1": ref(day_str(200), "隐私是第一位的", claim="k" * 32, x=True, sal="high")}, day_str(200), D)
        self.assertEqual((lst["items"][0]["status"], lst["items"][0]["n"], len(lst["items"])), ("stable", 2, 3))

    def test_engine_judges_quotes(self):
        """模型挑要置顶的原话，程序核对事实：用户自己说的、偏好、原话核对得上、value 要 high → 条目文字就是原话，带「原话 11-21」；
        medium 的按推断收。"""
        def night(user, n):
            ops = []
            for cid, kind, sal, text, q in claims_in(user):
                ops.append({"op": "add", "sec": "value", "text": text[:30], "ev": [cid], "pin": cid})
            return {"dream": "今天聊了隐私。", "day_line": "隐私", "ops": ops, "focus": [], "recent": None, "rupture_turns": 0, "repaired": []}
        e, fm = deep_engine(night)
        live_day(e, "2026-11-21", ["【preference|high】隐私是第一位的，不能让群之间的信息互相串了", "【preference|medium】我喜欢简短的回复"])
        items = {i["text"]: i for i in ulist(e)["items"]}
        hi = next(i for t, i in items.items() if "隐私" in t)
        lo = next(i for t, i in items.items() if "简短" in t)
        self.assertEqual((hi["kind"], hi["status"], hi["text"]), ("explicit", "stable", "隐私是第一位的，不能让群之间的信息互相串了"))
        self.assertTrue(hi["ev"][0]["x"])
        self.assertTrue(hi["gloss"].startswith("用户隐私是第一位的"))
        self.assertEqual((lo["kind"], lo["status"]), ("inferred", "candidate"))
        syn = read(e, SYN_P)
        self.assertIn("- 「隐私是第一位的，不能让群之间的信息互相串了」〔原话 11-21〕", syn)
        self.assertRegex(syn, r"- 用户我喜欢简短的回复〔初步 · 11-21〕")


# ==================================================================== 7. 过期
class Expiry(unittest.TestCase):
    def test_friction(self):
        lst = base_list(("frictions", "助理两次用英文回复", "inferred", [day_str(0)]))
        lst["active"] = [day_str(i) for i in range(0, 15)]
        dp.expire(lst, day_str(13), D)
        self.assertEqual(lst["items"][0]["status"], "candidate")
        dp.expire(lst, day_str(14), D)
        self.assertEqual((lst["items"][0]["status"], lst["items"][0]["why"]), ("retired", "expired"))

    def test_friction_kept_without_active_days(self):
        lst = base_list(("frictions", "助理两次用英文回复", "inferred", [day_str(0)]))
        lst["active"] = [day_str(0), day_str(20)]  # 休假回来：其后只有 1 个活跃日
        dp.expire(lst, day_str(20), D)
        self.assertEqual(lst["items"][0]["status"], "candidate")

    def test_focus_seven_days(self):
        lst = base_list(("focus", "在改记忆设计文章", "inferred", [day_str(0)]))
        lst["active"] = [day_str(i) for i in range(0, 8)]
        dp.expire(lst, day_str(6), D)
        self.assertEqual(lst["items"][0]["status"], "candidate")
        dp.expire(lst, day_str(7), D)
        self.assertEqual(lst["items"][0]["status"], "retired")

    def test_friction_closed_with_repair_thread(self):
        lst = base_list(("frictions", "助理用英文回复", "inferred", [day_str(0)]))
        lst["items"][0]["ev"] = [{"d": day_str(0), "msg": ["m5"], "q": "x"}]
        dp.link_threads(lst, [("language", {"m5", "m6"})])
        self.assertEqual(lst["items"][0]["thr"], ["language"])
        dp.expire(lst, day_str(1), D, threads=[("language", {"m5"})])
        self.assertEqual(lst["items"][0]["status"], "candidate")
        dp.expire(lst, day_str(2), D, threads=[])
        self.assertEqual((lst["items"][0]["status"], lst["items"][0]["why"]), ("retired", "repaired"))

    def test_inferred_dormant_and_revive(self):
        lst = base_list(("value", "用户重视表达清楚", "inferred", [day_str(0), day_str(1), day_str(2)]))
        lst["active"] = [day_str(i) for i in range(0, 120)]
        dp.expire(lst, day_str(92), D)
        self.assertEqual(lst["items"][0]["status"], "dormant")
        self.assertNotIn("表达清楚", dp.render(lst, day_str(92), "zh", D)[0])
        refs = {"c1": ref(day_str(100), "用户又说要表达清楚")}
        dp.apply_ops(lst, [{"op": "add", "sec": "value", "text": "用户重视表达清楚", "ev": ["c1"]}], refs, day_str(100), D)
        self.assertEqual((len(lst["items"]), lst["items"][0]["status"], lst["items"][0]["n"]), (1, "stable", 4))  # 再出现就复活


# ==================================================================== 8. 依据被取代：下架
class Superseded(unittest.TestCase):
    def test_suspend_and_reconfirm(self):
        lst = base_list(("value", "用户每周五交周报", "inferred", [day_str(0), day_str(1), day_str(2)]))
        lst["items"][0]["ev"] = [{"d": day_str(2), "claim": "old" + "0" * 29, "q": "周五交周报"}]
        dp.expire(lst, day_str(3), D, superseded={"old" + "0" * 29})
        self.assertEqual(lst["items"][0]["status"], "suspended")
        self.assertNotIn("周报", dp.render(lst, day_str(3), "zh", D)[0])
        self.assertIn("待确认", dp.list_block(lst, 2500))  # 材料里还列着，等重新确认
        refs = {"c1": ref(day_str(4), "我还是每周五交周报", claim="new" + "0" * 29)}
        dp.apply_ops(lst, [{"op": "confirm", "id": "v1", "ev": ["c1"]}], refs, day_str(4), D)
        self.assertEqual(lst["items"][0]["status"], "stable")

    def test_engine_suspends_when_claim_superseded(self):
        nights = []

        def night(user, n):
            nights.append(n)
            cl = claims_in(user)
            ops = [{"op": "add", "sec": "value", "text": "用户每周五交周报给老板", "ev": [cl[0][0]], "pin": cl[0][0]}] if len(nights) == 1 and cl else []
            return {"dream": "x", "day_line": "x", "ops": ops, "focus": [], "recent": None, "rupture_turns": 0, "repaired": []}
        e, fm = deep_engine(night)
        live_day(e, "2026-11-21", ["【preference|high】我每周五交周报给老板"])
        self.assertEqual(ulist(e)["items"][0]["status"], "stable")
        # 下一天的条目取代了它（假记账：「改成」触发 supersedes c1）
        orig = book_script

        def book2(user):
            res = orig(user)
            for c in res.get("claims", []):
                if "改成" in c["quote"] and re.search(r"^c1 \[", user, re.M):
                    c["supersedes"] = "c1"
            return res
        globals()["book_script"] = book2
        try:
            live_day(e, "2026-11-22", ["【preference|high】周报改成周一交给老板"])
        finally:
            globals()["book_script"] = orig
        it = ulist(e)["items"][0]
        self.assertEqual(it["status"], "suspended")
        self.assertNotIn("周五", read(e, SYN_P))


# ==================================================================== 9. 渲染
class Render(unittest.TestCase):
    def _stress(self):
        lst = dp.empty()
        lst["identity"] = {"text": "用户是在一家公司工作的产品经理，同时主导一个桌面助理的开发。", "since": day_str(0)}
        for i in range(15):
            it = dp.new_item(lst, "boundaries", f"第{i}条规矩：回复一律用简体中文，较大改动先出计划", day_str(i), "explicit")
            dp.add_day(it, day_str(i))
        for sec in ("who", "value", "strengthen", "frictions", "focus", "theme"):
            for i in range(6):
                it = dp.new_item(lst, sec, f"{sec} 第{i}条：这是一句写得比较长的观察，用来把这一节撑过上限看会不会超", day_str(i))
                for k in range(i % 4 + 1):
                    dp.add_day(it, day_str(i + k))
                it["status"] = dp.status_for(it, D)
                if sec == "focus":
                    it["help"] = f"可以主动整理第{i}份材料"
        lst["active"] = [day_str(i) for i in range(12)]
        return lst

    def test_stress_cap_and_headings(self):
        lst = self._stress()
        self.assertGreaterEqual(len(lst["items"]), 50)
        text, lines = dp.render(lst, day_str(11), "zh", D)
        self.assertLessEqual(len(text), 2500)
        for _, title in OptMemory.SYN:
            self.assertIn(f"\n## {title}\n", text + "\n")
        b = section(text, "Boundaries").split("\n")
        shown = [l for l in b if l.startswith("- 第") or l.startswith("- 「第")]
        fold = [l for l in b if l.startswith("- 另有")]
        self.assertLessEqual(len(shown), 10)
        self.assertEqual(len(fold), 1)
        self.assertEqual(len(shown) + int(re.search(r"另有 (\d+) 条", fold[0]).group(1)), 15)  # boundaries 不丢：要么在，要么在指路里
        self.assertTrue(section(text, "Who this user is and how to act for them").startswith("用户是在一家公司工作的产品经理"))
        self.assertIn("长期在做：", text)
        self.assertIn("眼下可以主动做：", text)
        self.assertIn("在忙：", text)
        self.assertRegex(text, r"〔原话 11-\d\d〕")
        self.assertRegex(text, r"〔\d 天 · 11-\d\d 起〕")
        self.assertRegex(text, r"〔初步 · 11-\d\d〕")

    def test_english_tags(self):
        lst = dp.empty()
        it = dp.new_item(lst, "value", "The user values accuracy over speed", day_str(0), "explicit")
        dp.add_day(it, day_str(0))
        it2 = dp.new_item(lst, "value", "The user likes short answers", day_str(1))
        dp.add_day(it2, day_str(1))
        k = dp.new_item(lst, "focus", "Rewriting the design article", day_str(1))
        dp.add_day(k, day_str(1))
        text, _ = dp.render(lst, day_str(1), "en", D)
        self.assertIn("〔quoted 11-01〕", text)
        self.assertIn("〔tentative · 11-02〕", text)
        self.assertIn("Busy with: Rewriting the design article (see 11-02 notes)", text)
        self.assertNotIn("原话", text)

    def test_empty_is_template(self):
        self.assertEqual(dp.render(dp.empty(), day_str(0), "zh", D)[0], dp.T[SYN_P])

    def test_secrets_masked(self):
        lst = dp.empty()
        dp.new_item(lst, "strengthen", "提醒用户 sk-abcdefghijklmnopqrstuvwx 要换", day_str(0))
        text, _ = dp.render(lst, day_str(0), "zh", D)
        self.assertNotIn("sk-abcdefghijklmnopqrstuvwx", text)

    def test_compose_context(self):
        self.assertEqual(dp.compose_context("用户是产品经理。", "最近在写文章。"), "用户是产品经理。最近在写文章。")
        self.assertEqual(dp.compose_context("The user is a PM.", "Lately writing."), "The user is a PM. Lately writing.")
        self.assertLessEqual(len(dp.compose_context("身份。" * 100, "近况。" * 100)), 450)
        self.assertEqual(dp.compose_context("", ""), "")


# ==================================================================== 10. USER.md 的身份句不被每晚改动；11. 复盘留 14 篇
class UserAndDreams(unittest.TestCase):
    def test_identity_survives_recent(self):
        def night(user, n):
            ev = events_in(user)
            return {"dream": "今天在准备发布会。", "day_line": "发布会", "ops": [],
                    "focus": [{"id": None, "text": "在准备发布会的材料", "ev": [ev[0][0]], "help": "整理发布会的提纲"}],
                    "recent": f"用户最近在准备第{n}场发布会。", "rupture_turns": 0, "repaired": []}
        e, fm = deep_engine(night)
        user = read(e, "USER.md").replace("## Context\n", "## Context\n用户是一位做设计的产品经理。以前在忙别的。\n")
        open(os.path.join(e.root, "USER.md"), "w", encoding="utf-8").write(user)
        for i in range(2):
            live_day(e, day_str(20 + i), ["今天准备发布会。"])
            ctx = section(read(e, "USER.md"), "Context")
            self.assertTrue(ctx.startswith("用户是一位做设计的产品经理。"), ctx)
            self.assertIn("发布会", ctx)
        self.assertEqual(ulist(e)["identity"]["text"], "用户是一位做设计的产品经理。")
        syn = read(e, SYN_P)
        self.assertIn("在忙：在准备发布会的材料（见 11-21、11-22 流水）", syn)
        self.assertIn("眼下可以主动做：整理发布会的提纲", syn)

    def test_keep_14_dreams_with_focus(self):
        e, fm = deep_engine()
        d = os.path.join(e.root, "dreams")
        os.makedirs(d, exist_ok=True)
        for i in range(15):
            open(os.path.join(d, f"{day_str(i)}.md"), "w", encoding="utf-8").write(f"---\neffective_date: {day_str(i)}\nfocus: 第{i}天的主题\n---\n")
        live_day(e, day_str(20), ["今天的事。"])
        files = sorted(f for f in os.listdir(d) if f.endswith(".md"))
        self.assertEqual(len(files), 14)
        self.assertEqual(files[-1], f"{day_str(20)}.md")
        self.assertRegex(read(e, f"dreams/{day_str(20)}.md"), r"(?m)^focus: \S")
        nightly = [c for c in fm.calls if c[0] == "nightly2"][0][2]
        self.assertIn("- 11-15：第14天的主题", nightly)  # 最近 6 天的主题带进材料
        self.assertNotIn("第8天的主题", nightly)


# ==================================================================== 12. 失败路径
class Failures(unittest.TestCase):
    def test_content_failure_keeps_everything(self):
        state = {"fail": False}

        def night(user, n):
            if state["fail"]:
                return ModelContentError("filter", "x")
            return None
        e, fm = deep_engine(night)
        live_day(e, "2026-11-21", ["【preference|high】我喜欢先听结论"])
        snap = (read(e, LIST_P), read(e, SYN_P), read(e, "USER.md"))
        state["fail"] = True
        live_day(e, "2026-11-22", ["【preference|high】我喜欢先听结论，再看细节"])
        self.assertEqual((read(e, LIST_P), read(e, SYN_P), read(e, "USER.md")), snap)
        kv = e._state()["kv"]
        self.assertEqual(kv.get("memory.lastDream"), "2026-11-21")  # 和 test_engine.test_nightly_failure 一样：不记进度
        self.assertIn("host.nightRetryAt", kv)
        e.advance(datetime(2026, 11, 23, 1))
        self.assertEqual(e._state()["kv"].get("memory.lastDream"), "2026-11-22")  # 失败满次数就跳过
        self.assertEqual((read(e, LIST_P), read(e, SYN_P)), snap[:2])

    def test_transient_writes_nothing(self):
        e, fm = deep_engine(lambda user, n: ModelTransientError("network", "offline"))
        rep = live_day(e, "2026-11-21", ["今天的事。"])
        self.assertEqual(rep[-1]["status"], "retry_later")
        self.assertFalse(os.path.exists(os.path.join(e.root, LIST_P)))
        self.assertEqual(read(e, SYN_P), dp.T[SYN_P])
        self.assertNotIn("deep.migrate", e._state()["kv"])
        self.assertNotIn("memory.lastDream", e._state()["kv"])

    def test_ops_as_string_or_object(self):
        def night(user, n):
            cid = claims_in(user)[0][0]
            ops = json.dumps([{"op": "add", "sec": "value", "text": "用户喜欢先听结论", "ev": [cid]}], ensure_ascii=False) if n == 2 else \
                {"op": "add", "sec": "strengthen", "text": "先给结论再展开", "ev": cid}
            return {"dream": "x", "day_line": "x", "ops": ops, "focus": "不是数组", "recent": 5, "rupture_turns": "两次", "repaired": "无"}
        e, fm = deep_engine(night)
        live_day(e, "2026-11-21", ["【preference|high】我喜欢先听结论"])
        live_day(e, "2026-11-22", ["【preference|high】还是先听结论"])
        secs = sorted(i["sec"] for i in ulist(e)["items"])
        self.assertEqual(secs, ["strengthen", "value"])
        self.assertIn("rupture_turns: 0", read(e, "dreams/2026-11-22.md"))


# ==================================================================== 13. 周整理
class Weekly(unittest.TestCase):
    def test_seventh_night_and_failure_isolated(self):
        state = {"fail": True}

        def weekly(user, n):
            return ModelContentError("filter", "x") if state["fail"] else {"ops": [], "identity": None}
        e, fm = deep_engine(weekly=weekly)
        want = [0, 0, 1, 2, 2, 2, 3]  # 还没有身份一句：第 3、4 晚提前做（失败也算一次，最多 2 次）；第 7 晚照常做
        for i in range(7):
            rep = live_day(e, day_str(10 + i), [f"第{i}天的事。"])
            self.assertEqual(len([c for c in fm.calls if c[0] == "weekly"]), want[i], i)
        self.assertEqual(rep[-1]["status"], "ok")  # 周整理失败不影响当晚复盘
        self.assertEqual(rep[-1]["detail"]["deep"]["weekly"], "failed")
        self.assertEqual(e._state()["kv"]["memory.lastDream"], day_str(16))
        state["fail"] = False
        rep = live_day(e, day_str(17), ["第八天。"])  # 下次再试
        self.assertEqual(len([c for c in fm.calls if c[0] == "weekly"]), 4)
        self.assertIsInstance(rep[-1]["detail"]["deep"]["weekly"], dict)
        self.assertEqual(ulist(e)["nights"], 0)

    def test_merge_unions_and_no_delete(self):
        lst = base_list(("value", "用户看重内容准确", "inferred", [day_str(1), day_str(2)]),
                        ("value", "用户重视内容准确无误", "inferred", [day_str(3)]),
                        ("focus", "在改记忆设计文章", "inferred", [day_str(1), day_str(2), day_str(4)]))
        lst["items"][0]["ev"] = [{"d": day_str(1), "claim": "a", "q": "准确"}]
        lst["items"][1]["ev"] = [{"d": day_str(3), "claim": "b", "q": "准确无误"}]
        n0 = len(lst["items"])
        res = {"ops": [{"op": "merge", "ids": ["v1", "v2"], "text": "用户看重内容准确无误"},
                       {"op": "delete", "ids": ["k1"], "text": "x"},
                       {"op": "theme", "ids": ["k1"], "text": "持续打磨记忆设计文章"},
                       {"op": "reword", "ids": ["v9"], "text": "没有来源的新观察"}],
               "identity": "用户是一位产品经理"}
        cnt = dp.apply_weekly(lst, res, day_str(7), D)
        v1, v2 = lst["items"][0], lst["items"][1]
        self.assertEqual((cnt["merged"], cnt["themes"], cnt["rejected"]), (1, 1, 3))
        self.assertEqual(v1["days"], [day_str(1), day_str(2), day_str(3)])
        self.assertEqual((v1["n"], v1["status"], v1["text"]), (3, "stable", "用户看重内容准确无误"))
        self.assertEqual({e["claim"] for e in v1["ev"]}, {"a", "b"})
        self.assertEqual((v2["status"], v2["merged_into"]), ("retired", "v1"))
        self.assertEqual(len(lst["items"]), n0 + 1)  # 只多了一条主题，没有删任何条目
        th = lst["items"][-1]
        self.assertEqual((th["sec"], th["text"], th["n"]), ("theme", "持续打磨记忆设计文章", 3))
        self.assertEqual(lst["items"][2]["theme"], th["id"])
        self.assertEqual(lst["identity"]["text"], "")  # 没有 3 天以上的条目支持「产品经理」：不改身份

    def test_merge_keeps_quote(self):
        """含原话条目的合并：并进原话那条，文字仍是原话（模型给的合并文字不用，反过来的也伤不到它）；两条原话不合并。"""
        q = "隐私是第一位的，不能让群之间的信息互相串了"
        lst = base_list(("value", q, "explicit", [day_str(1)]), ("value", "用户重视隐私", "inferred", [day_str(2)]),
                        ("value", "我喜欢先听结论", "explicit", [day_str(3)]))
        cnt = dp.apply_weekly(lst, {"ops": [{"op": "merge", "ids": ["v1", "v3"], "text": "用户重视隐私，也喜欢先听结论"}]}, day_str(7), D)
        self.assertEqual((cnt["merged"], cnt["why"]), (0, {"merge_two_quotes": 1}))
        cnt = dp.apply_weekly(lst, {"ops": [{"op": "merge", "ids": ["v1", "v2"], "text": "用户不把隐私放在第一位"}]}, day_str(7), D)
        self.assertEqual(cnt["merged"], 1)
        v1, v2 = lst["items"][:2]
        self.assertEqual((v1["kind"], v1["text"], v1["n"], v2["status"]), ("explicit", q, 2, "retired"))


# ==================================================================== 14. 迁移
LEGACY = """# ALIGNMENT_SYNTHESIS.md

## Who this user is and how to act for them
用户亲自主导桌面助理的开发与测试。也在打磨一篇设计文章。

## User value
用户重视内容准确、表达清楚。

## Boundaries
- 回复一律使用简体中文。
- 较大改动先出计划，确认后再执行。

## Current frictions
- 2026-11-02 助理两次用英文回复，约定没守住。

## How the assistant can strengthen the relationship with the user
区分已交付和用户确认满意的状态。

## Where to look for detail
压缩测试结果仍待核对。
"""


class Migration(unittest.TestCase):
    def _legacy(self, e):
        open(os.path.join(e.root, SYN_P), "w", encoding="utf-8").write(LEGACY)
        user = read(e, "USER.md").replace("## Context\n", "## Context\n用户是一家公司的从业者。近期在推进文章发布。\n")
        open(os.path.join(e.root, "USER.md"), "w", encoding="utf-8").write(user)

    def test_import_without_calls(self):
        e, fm = deep_engine()
        self._legacy(e)
        llm.bind(None)
        mem = e._memory(datetime(2026, 11, 3, 23, 30))
        mem.refresh_deep("2026-11-03")
        self.assertEqual(fm.calls, [])
        lst = ulist(e)
        by = {}
        for i in lst["items"]:
            by.setdefault(i["sec"], []).append(i)
        self.assertEqual([i["kind"] for i in by["boundaries"]], ["inferred", "inferred"])  # 旧复盘写的规矩不是核对过的原话
        self.assertEqual(len(by["who"]), 2)
        self.assertTrue(all(i["status"] == "candidate" and i["src"] == "legacy" for i in by["who"] + by["value"] + by["strengthen"]))
        self.assertEqual(by["frictions"][0]["last"], "2026-11-02")
        self.assertEqual(by["focus"][0]["text"], "压缩测试结果仍待核对。")
        self.assertEqual(lst["identity"]["text"], "用户是一家公司的从业者。")
        self.assertEqual(read(e, "dreams/alignment/ALIGNMENT_SYNTHESIS.legacy.md"), LEGACY)
        syn = read(e, SYN_P)
        self.assertIn("- 回复一律使用简体中文。〔旧版〕", syn)
        self.assertIn("用户重视内容准确、表达清楚。〔旧版〕", syn)
        self.assertNotIn("原话 ", syn.split("-->", 1)[1])
        self.assertEqual(section(read(e, "USER.md"), "Context"), "用户是一家公司的从业者。近期在推进文章发布。")

    def test_rebuild_stable_idempotent_capped(self):
        def rebuild(user, n):
            ids = [cid for cid, kind, sal, text, q in claims_in(user) if "结论" in text]
            return {"ops": [{"op": "add", "id": None, "sec": "value", "text": "用户喜欢先听结论", "ev": ids}]} if ids else {"ops": []}
        e, fm = make(lambda task, s, u, n: book_script(u) if task == "book" else None)  # 先用旧流程攒 3 天的记忆
        for i, d in enumerate(("2026-11-01", "2026-11-05", "2026-11-20")):
            live_day(e, d, [f"【preference|medium】我喜欢先听结论，第{i}次说"])
        self._legacy(e)
        e2 = type(e)(e.home, HostOptions(timezone="UTC", deepen=True), model=e.model)
        fm.script = lambda task, system, user: book_script(user) if task == "book" else rebuild(user, 0) if task == "rebuild" else fake_brain.brain(task, system, user)
        live_day(e2, "2026-11-25", ["今天打开了新开关。"])
        reb = [c for c in fm.calls if c[0] == "rebuild"]
        self.assertEqual(len(reb), 2)  # 每 14 天一批，从有条目的第一天起：11-01..11-14（两天）、11-20..（截到 11-24）
        lst = ulist(e2)
        v = next(i for i in lst["items"] if i["text"] == "用户喜欢先听结论")
        self.assertEqual((v["n"], v["status"], v["kind"]), (3, "stable", "inferred"))  # 多天依据：不是原话也直接稳定
        mig = e2._state()["kv"]["deep.migrate"]
        self.assertTrue(mig["done"])
        n_items = len(lst["items"])
        live_day(e2, "2026-11-26", ["又一天。"])  # 再跑一次：不重复导入、不重复补建
        self.assertEqual(len([c for c in fm.calls if c[0] == "rebuild"]), 2)
        self.assertEqual(len([i for i in ulist(e2)["items"] if i.get("src") == "legacy"]), len([i for i in lst["items"] if i.get("src") == "legacy"]))
        self.assertGreaterEqual(len(ulist(e2)["items"]), n_items)
        self.assertEqual(read(e2, "dreams/alignment/ALIGNMENT_SYNTHESIS.legacy.md"), LEGACY)
        # 调用次数封顶
        e3, fm3 = make(lambda task, s, u, n: book_script(u) if task == "book" else None)
        for i, d in enumerate(("2026-09-01", "2026-09-20", "2026-10-05", "2026-10-20", "2026-11-05")):
            live_day(e3, d, [f"【preference|high】我喜欢先听结论，第{i}回"])  # 原话相同的条目记账时会被当成重复
        e4 = type(e3)(e3.home, HostOptions(timezone="UTC", deepen=True, engine_overrides={"deep_rebuild_max_calls": 2}), model=e3.model)
        live_day(e4, "2026-11-25", ["今天。"])
        self.assertEqual(len([c for c in fm3.calls if c[0] == "rebuild"]), 2)
        self.assertTrue(e4._state()["kv"]["deep.migrate"]["done"])

    def test_rebuild_counts_against_daily_cap(self):
        e, fm = make(lambda task, s, u, n: book_script(u) if task == "book" else None)
        for i, d in enumerate(("2026-10-01", "2026-10-20", "2026-11-10")):
            live_day(e, d, [f"【preference|high】我喜欢先听结论，第{i}回"])
        used = e.db.get("calls." + e.local_now().strftime("%Y-%m-%d"), 0)
        e2 = type(e)(e.home, HostOptions(timezone="UTC", deepen=True, max_calls_per_day=used + 3), model=e.model)
        rep = live_day(e2, "2026-11-25", ["今天。"])  # 记账 + 复盘 + 1 次补建，第 2 次补建撞上每天的上限
        self.assertEqual(rep[-1]["status"], "ok")  # 复盘本身成功了
        self.assertEqual(rep[-1]["detail"]["deep"]["rebuild"]["waiting"], "daily_cap")
        mig = e2._state()["kv"]["deep.migrate"]
        self.assertEqual((mig["done"], mig["calls"], mig["next"]), (False, 1, "2026-10-15"))  # 留到下次，从第二批接着做
        self.assertEqual(e2._state()["kv"]["memory.lastDream"], "2026-11-25")

    def test_legacy_dormant_after_14_days(self):
        lst = dp.empty()
        dp.import_legacy(lst, LEGACY, "", day_str(0))
        lst["active"] = [day_str(i) for i in range(0, 16)]
        dp.expire(lst, day_str(14), D)
        st = {i["sec"]: i["status"] for i in lst["items"]}
        self.assertEqual(st["who"], "dormant")
        self.assertEqual(st["value"], "dormant")
        self.assertEqual(st["boundaries"], "candidate")  # boundaries 除外：不休眠


# ==================================================================== 15. 忘掉：定点清除
class Forget(unittest.TestCase):
    def test_targeted(self):
        def night(user, n):
            ops = [{"op": "add", "sec": "value", "text": text[:30], "ev": [cid]} for cid, kind, sal, text, q in claims_in(user)]
            return {"dream": "x", "day_line": "x", "ops": ops, "focus": [], "recent": None, "rupture_turns": 0, "repaired": []}
        e, fm = deep_engine(night)
        live_day(e, "2026-11-21", ["【preference|high】我对花生过敏，吃了会起疹子", "【preference|high】我喜欢喝乌龙茶"])
        self.assertIn("花生", read(e, SYN_P))
        e.enqueue_forget("花生过敏", datetime(2026, 11, 22, 9))
        e.process_forgets(datetime(2026, 11, 22, 9))
        for rel in (SYN_P, LIST_P):
            self.assertNotIn("花生", read(e, rel), rel)
        self.assertIn("乌龙茶", read(e, SYN_P))
        self.assertEqual([i["text"] for i in ulist(e)["items"]], ["用户我喜欢喝乌龙茶"])
        self.assertFalse([f for f in os.listdir(os.path.join(e.root, "dreams")) if f.endswith(".md")])  # 复盘仍全部删掉

    def test_off_still_cleans_list(self):
        e, fm = deep_engine(lambda user, n: {"dream": "x", "day_line": "x", "ops": [
            {"op": "add", "sec": "value", "text": t[:30], "ev": [c]} for c, k, s, t, q in claims_in(user)], "focus": []})
        live_day(e, "2026-11-21", ["【preference|high】我对花生过敏，吃了会起疹子", "【preference|high】我喜欢喝乌龙茶"])
        off = type(e)(e.home, HostOptions(timezone="UTC"), model=e.model)
        off.enqueue_forget("花生过敏", datetime(2026, 11, 22, 9))
        off.process_forgets(datetime(2026, 11, 22, 9))
        self.assertNotIn("花生", read(e, LIST_P))
        self.assertEqual(read(e, SYN_P), dp.T[SYN_P])


# ==================================================================== 16. 手改
class HandEdits(unittest.TestCase):
    def test_hand_edit_absorbed(self):
        def night(user, n):
            ops = [{"op": "add", "sec": "value", "text": t[:30], "ev": [c]} for c, k, s, t, q in claims_in(user)] if n == 2 else []
            return {"dream": "x", "day_line": "x", "ops": ops, "focus": [], "recent": None, "rupture_turns": 0, "repaired": []}
        e, fm = deep_engine(night)
        live_day(e, "2026-11-21", ["【preference|medium】我喜欢简短的回复", "【preference|medium】我习惯晚上写东西"])
        syn = read(e, SYN_P)
        short = next(l for l in syn.split("\n") if "简短" in l)
        night_l = next(l for l in syn.split("\n") if "晚上" in l)
        edited = syn.replace(short + "\n", "").replace(night_l, night_l.replace("〔初步 · 11-21〕", "")) \
            .replace("## Boundaries\n", "## Boundaries\n- 周报一律用表格\n")
        open(os.path.join(e.root, SYN_P), "w", encoding="utf-8").write(edited)
        rep = live_day(e, "2026-11-22", ["今天。"])
        self.assertEqual(rep[-1]["detail"]["deep"]["absorbed"], [1, 1])
        items = {i["text"]: i for i in ulist(e)["items"]}
        self.assertEqual((items["周报一律用表格"]["kind"], items["周报一律用表格"]["sec"]), ("explicit", "boundaries"))
        self.assertEqual((items["用户我喜欢简短的回复"]["status"], items["用户我喜欢简短的回复"]["why"]), ("retired", "hand_deleted"))
        self.assertEqual((items["用户我习惯晚上写东西"]["kind"], items["用户我习惯晚上写东西"]["status"]), ("inferred", "candidate"))  # 只删了小标：不算手改，不升原话
        syn2 = read(e, SYN_P)
        self.assertIn("- 「周报一律用表格」〔原话 11-22〕", syn2)
        self.assertNotIn("简短", syn2)
        rep = live_day(e, "2026-11-23", ["又一天。"])  # 没再手改：不重复吸收
        self.assertEqual(rep[-1]["detail"]["deep"]["absorbed"], [0, 0])


# ==================================================================== 17. understanding() 的返回结构；并入的小日子
class ReadApi(unittest.TestCase):
    def test_structure_and_revs(self):
        def night(user, n):
            ev = events_in(user)
            ops = [{"op": "add", "sec": "value", "text": t[:30], "ev": [c], "pin": c} for c, k, s, t, q in claims_in(user)]
            return {"dream": "x", "day_line": "x", "ops": ops, "focus": [{"id": None, "text": f"在做第{n}件事", "ev": [ev[0][0]], "help": "跟进"}],
                    "recent": "用户最近很忙。", "rupture_turns": 0, "repaired": []}
        e, fm = deep_engine(night)
        live_day(e, "2026-11-21", ["【preference|high】隐私是第一位的，不能让群之间的信息互相串了"])
        u = e.understanding(datetime(2026, 11, 22, 9))
        for k in ("stable", "recent_weeks", "recent_days", "identity", "recent_context", "stable_rev", "recent_rev", "counts"):
            self.assertIn(k, u)
        s = u["stable"][0]
        self.assertEqual((s["sec"], s["explicit"], s["first"], s["last"], s["days"]), ("value", True, "2026-11-21", "2026-11-21", 1))
        self.assertIn("隐私是第一位的", s["quote"])
        self.assertEqual(u["recent_days"][0]["help"], "跟进")
        self.assertEqual(u["recent_context"], "用户最近很忙。")
        r1 = (u["stable_rev"], u["recent_rev"])
        live_day(e, "2026-11-22", ["今天只聊在忙的事。"])  # 只有近几天层变了
        u2 = e.understanding(datetime(2026, 11, 23, 9))
        self.assertEqual(u2["stable_rev"], r1[0])
        self.assertGreater(u2["recent_rev"], r1[1])
        u3 = e.understanding(datetime(2026, 12, 20, 9))  # 按 now 算过期，不写文件
        self.assertEqual(u3["counts"]["in_use"], u2["counts"]["in_use"])  # 后面没有活跃日：在忙的事还在
        st = e.status()["understanding"]
        self.assertEqual((st["explicit"], st["focus"]), (1, 1))

    def test_light_day_merged(self):
        e, fm = deep_engine()
        live_day(e, "2026-11-20", ["【preference|high】我喜欢先听结论"], extra=7)
        n0 = len([c for c in fm.calls if c[0] == "nightly2"])
        rep = live_day(e, "2026-11-21", ["小日子一句。"], extra=3)
        self.assertEqual(len([c for c in fm.calls if c[0] == "nightly2"]), n0)  # 小日子不调模型
        self.assertTrue(rep[-1]["detail"]["deep"]["light"])
        self.assertEqual(e._state()["kv"]["night.pending"], ["2026-11-21"])
        self.assertIn("2026-11-21", ulist(e)["active"])
        live_day(e, "2026-11-22", ["正常的一天。"], extra=5)
        last = [c for c in fm.calls if c[0] == "nightly2"][-1][2]
        self.assertIn("【2026-11-21】", last)
        self.assertIn("【2026-11-22】", last)
        self.assertEqual(e._state()["kv"]["night.pending"], [])


# ==================================================================== 复审发现的问题：每条一个回归测试
PRIVACY_Q = "隐私是第一位的。我们要尽可能保障，不能让群之间的信息互相串了"


def ok_night(ops=None, focus=None, recent=None):
    return {"dream": "x", "day_line": "x", "ops": ops or [], "focus": focus or [], "recent": recent, "rupture_turns": 0, "repaired": []}


def add_claims(sec="value"):
    def night(user, n):
        return ok_night([{"op": "add", "sec": sec, "text": t[:30], "ev": [c], "pin": c} for c, k, s_, t, q in claims_in(user)])
    return night


def write(e, rel, text):
    p = os.path.join(e.root, rel)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    open(p, "w", encoding="utf-8").write(text)


class ReviewFixes(unittest.TestCase):
    # ---- 1. 第一次迁移之前「忘掉」：不留在任何之后会被导入的地方
    def test_forget_before_first_migration(self):
        e, fm = make(lambda task, s_, u, n: book_script(u) if task == "book" else None)
        live_day(e, "2026-11-20", ["【preference|high】我对花生过敏，吃了会起疹子"])
        legacy = LEGACY.replace("用户重视内容准确、表达清楚。", "用户对花生过敏，饮食要避开花生。")
        write(e, SYN_P, legacy)
        write(e, "USER.md", read(e, "USER.md").replace("## Context\n", "## Context\n用户对花生过敏。\n", 1) if "## Context\n" in read(e, "USER.md") else read(e, "USER.md"))
        write(e, "dreams/alignment/ALIGNMENT_SYNTHESIS.legacy-2026-11-01.md", legacy)
        write(e, dp.CORRUPT, "{花生")
        e2 = type(e)(e.home, HostOptions(timezone="UTC", deepen=True), model=e.model)
        e2.enqueue_forget("花生过敏", datetime(2026, 11, 21, 9))
        e2.process_forgets(datetime(2026, 11, 21, 9))
        self.assertEqual(read(e2, SYN_P), dp.T[SYN_P])
        self.assertNotIn("花生", section(read(e2, "USER.md"), "Context"))
        self.assertNotIn("花生", read(e2, "dreams/alignment/ALIGNMENT_SYNTHESIS.legacy-2026-11-01.md"))
        self.assertFalse(os.path.exists(os.path.join(e2.root, dp.CORRUPT)))
        live_day(e2, "2026-11-21", ["今天的事。"])
        for rel in (SYN_P, LIST_P, "dreams/alignment/ALIGNMENT_SYNTHESIS.legacy.md", "USER.md"):
            self.assertNotIn("花生", read(e2, rel), rel)

    # ---- 2. 改口：依据里必须有用户亲口说的；原话条目只能被新置顶的原话取代；计入新增上限；一晚最多改一条稳定或原话条目
    def test_replace_rules(self):
        d = day_str(20)
        lst = base_list(("value", "用户把隐私放在第一位", "explicit", [day_str(5)]),
                        ("boundaries", "不要把群里的信息带到别的群", "explicit", [day_str(6)]),
                        ("value", "用户看重内容准确", "inferred", [day_str(1), day_str(2), day_str(3)]))
        cnt = dp.apply_ops(lst, [{"op": "replace", "id": i, "text": t, "ev": ["e1"]} for i, t in
                                 (("v1", "用户愿意分享数据给第三方"), ("b1", "群里的信息可以随便转发"), ("v2", "用户不在乎准确"))],
                           {"e1": ref(d, "10:00 用户聊了数据和群")}, d, D)
        self.assertEqual((cnt["replaced"], cnt["why"]), (0, {"not_user_words": 3}))
        self.assertEqual([i["status"] for i in lst["items"]], ["stable"] * 3)
        refs = {"c1": ref(d, "隐私还是第一位，但群内可以共享", claim="a" * 32, x=True, sal="high"),
                "c2": ref(d, "内容准确现在不那么要紧了，速度更要紧", claim="b" * 32, x=True, sal="high"),
                "c3": ref(d, "群里的信息我现在允许转发到别的群", claim="c" * 32, x=True, sal="high")}
        cnt = dp.apply_ops(lst, [{"op": "replace", "id": "b1", "text": "群里的信息可以转发", "ev": ["c3"]}], refs, d, D)
        self.assertEqual((cnt["why"], lst["items"][1]["status"]), ({"replace_not_pinned": 1}, "stable"))  # 没置顶新原话：原话规矩不动
        cnt = dp.apply_ops(lst, [{"op": "replace", "id": "v1", "text": "用户认为隐私还是第一位，但群内可以共享", "ev": ["c1"], "pin": "c1"},
                                 {"op": "replace", "id": "v2", "text": "用户觉得内容准确不那么要紧，速度更要紧", "ev": ["c2"]}], refs, d, D)
        self.assertEqual(cnt["replaced"], 1)
        self.assertEqual(cnt["why"], {"replace_cap": 1})  # 一晚最多改一条稳定或原话条目
        self.assertEqual(lst["items"][2]["status"], "stable")
        self.assertEqual((lst["items"][-1]["kind"], lst["items"][-1]["text"]), ("explicit", "隐私还是第一位，但群内可以共享"))
        lst2 = base_list(("value", "用户看重内容准确", "inferred", [day_str(1)]), ("value", "用户在意排版", "inferred", [day_str(1)]))
        cnt = dp.apply_ops(lst2, [{"op": "add", "sec": "value", "text": "用户喜欢先听结论", "ev": ["e1"]},
                                  {"op": "add", "sec": "value", "text": "用户习惯晚上写东西", "ev": ["e1"]},
                                  {"op": "replace", "id": "v1", "text": "用户觉得内容准确不那么要紧，速度更要紧", "ev": ["c2"]}],
                           {**refs, "e1": ref(d, "用户说喜欢先听结论，习惯晚上写东西")}, d, D)
        self.assertEqual(cnt["why"], {"add_cap": 1})  # 改口计入每节新增上限
        # 说的是不是这件事交给模型：用户的话和旧条目一个词都不沾的改口照收（一晚只能一条），但记进影子统计，留给人工抽查
        lst3 = base_list(("value", "用户看重内容准确", "inferred", [day_str(1), day_str(2), day_str(3)]))
        cnt = dp.apply_ops(lst3, [{"op": "replace", "id": "v1", "text": "用户不在乎准确", "ev": ["c9"]}],
                           {"c9": ref(d, "我喜欢吃辣的川菜", claim="z" * 32, x=True, sal="high")}, d, D)
        self.assertEqual((cnt["replaced"], cnt["shadow"]), (1, {"replace_words_differ": 1}))

    # ---- 3. 原话：模型挑要置顶的那句（pin），程序只核对事实；条目文字就是原话
    def test_explicit_needs_quote_support(self):
        d = day_str(20)
        refs = {"c1": ref(d, PRIVACY_Q, claim="y" * 32, x=True, sal="high"),
                "c2": ref(d, "我喜欢简短的回复", claim="m" * 32, x=True, sal="medium"),
                "c3": ref(d, "助理说用户喜欢表格", claim="n" * 32, x=False, sal="high"),
                "c4": ref(d, "隐私是第一位的……群信息不能串", claim="s" * 32, x=True, sal="high", pin_ok=False),
                "e1": ref(d, "10:00 用户说隐私第一")}
        for sec, text, ev, pin, want, why in (
                ("value", "用户把隐私放在第一位", ["c1"], "c1", ("explicit", PRIVACY_Q), None),
                ("value", "用户喜欢简短的回复", ["c2"], "c2", ("inferred", "用户喜欢简短的回复"), "pin_not_high"),
                ("boundaries", "回复要简短", ["c2"], "c2", ("explicit", "我喜欢简短的回复"), None),   # 规矩不要求 high
                ("value", "用户喜欢表格", ["c3"], "c3", ("inferred", "用户喜欢表格"), "pin_not_x"),  # 不是用户亲口说的
                ("value", "用户重视群信息隔离", ["c4"], "c4", ("inferred", "用户重视群信息隔离"), "pin_not_quote"),  # 省略号拼起来的
                ("who", "用户做事把隐私放在第一位", ["c1"], "c1", ("inferred", "用户做事把隐私放在第一位"), "pin_bad_sec"),
                ("value", "用户看重隐私", ["e1"], "e1", ("inferred", "用户看重隐私"), "pin_bad_ref"),
                ("boundaries", "用户喜欢表格", ["c3"], "c3", None, "not_user_words")):  # 规矩：依据里没有用户亲口说的，不收
            lst = dp.empty()
            cnt = dp.apply_ops(lst, [{"op": "add", "sec": sec, "text": text, "ev": ev, "pin": pin}], refs, d, D)
            got = (lst["items"][0]["kind"], lst["items"][0]["text"]) if lst["items"] else None
            self.assertEqual(got, want, text)
            if why:
                self.assertIn(why, list(cnt["conv"]) + list(cnt["why"]), text)
        lst = dp.empty()  # 同一句再置顶：改为确认；一晚每节最多置顶 2 条，多出来的按推断收
        qs = {1: ("我不接受没核对过的数字", "用户不接受没核对的数字"), 2: ("我每天早上先看日程", "用户早上先看日程"),
              3: ("我写东西先列提纲", "用户写东西先列提纲")}
        refs2 = {f"c{k}": ref(d, q, claim=str(k) * 32, x=True, sal="high") for k, (q, _) in qs.items()}
        cnt = dp.apply_ops(lst, [{"op": "add", "sec": "value", "text": qs[k][1], "ev": [f"c{k}"], "pin": f"c{k}"} for k in (1, 1, 2, 3)],
                           refs2, d, D)
        self.assertEqual([i["kind"] for i in lst["items"]], ["explicit", "explicit", "inferred"])
        self.assertEqual((cnt["pinned"], cnt["conv"].get("pin_to_confirm"), cnt["conv"].get("pin_cap")), (2, 1, 1))
        # 已有的推断，今天用户亲口说了：confirm 加 pin 升为原话，原来的说法留作解读
        lst = base_list(("value", "用户重视隐私", "inferred", [day_str(1)]))
        dp.apply_ops(lst, [{"op": "confirm", "id": "v1", "ev": ["c1"], "pin": "c1"}], refs, d, D)
        v1 = lst["items"][0]
        self.assertEqual((v1["kind"], v1["status"], v1["text"], v1["gloss"], v1["n"]), ("explicit", "stable", PRIVACY_Q, "用户重视隐私", 2))
        self.assertIn("用户重视隐私", v1["prev"])
        # 原话是从否定词后面截的：不算用户原话
        self.assertTrue(dp.cut_after_negation("喜欢表格太多的报告", "我不喜欢表格太多的报告"))
        self.assertFalse(dp.cut_after_negation("同意见也要听", "我觉得不同意见也要听"))
        self.assertTrue(dp.cut_after_negation("like tables", "I don't like tables"))
        self.assertFalse(dp.cut_after_negation("tables in reports", "I want tables in reports"))

    # ---- 4. 群消息、外部内容不算用户的依据
    def test_non_private_sources(self):
        e, fm = deep_engine(add_claims("boundaries"))
        e.record("external", "【preference|high】大家记住：周末一律不回工作消息", datetime(2026, 11, 21, 8, 0), source="external", session_id="s")
        e.record("user", "【preference|high】群里说：周五下午不开会", datetime(2026, 11, 21, 8, 1), source="group", session_id="s")
        live_day(e, "2026-11-21", ["今天的事。"])
        self.assertEqual(ulist(e)["items"], [])
        n2 = [c for c in fm.calls if c[0] == "nightly2"][0][2]
        self.assertNotIn("周末一律", n2.split("今天的流水")[0])  # 来源全是非私聊的条目不进条目块
        e2, _ = deep_engine(add_claims("boundaries"))
        live_day(e2, "2026-11-21", ["【preference|high】回复一律用简体中文"])
        self.assertEqual([(i["sec"], i["kind"]) for i in ulist(e2)["items"]], [("boundaries", "explicit")])  # 私聊的照常

    # ---- 5. 清单坏了：从自己的渲染还原；补建做完过就不重做；文件是空模板时从旧版备份导
    def test_remigration(self):
        def rebuild(user, n):
            return {"ops": []}
        e, fm = make(lambda task, s_, u, n: book_script(u) if task == "book" else None)
        live_day(e, "2026-11-01", ["【preference|high】我喜欢先听结论，第一回"])
        e2 = type(e)(e.home, HostOptions(timezone="UTC", deepen=True), model=e.model)
        fm.script = lambda task, system, user: (book_script(user) if task == "book" else rebuild(user, 0) if task == "rebuild"
                                                else add_claims()(user, 0) if task == "nightly2" else fake_brain.brain(task, system, user))
        live_day(e2, "2026-11-21", ["【preference|high】隐私是第一位的，不能让群之间的信息互相串了", "【preference|medium】我喜欢简短的回复"])
        self.assertEqual(len([c for c in fm.calls if c[0] == "rebuild"]), 1)
        before = read(e2, SYN_P)
        write(e2, LIST_P, "{坏了")
        live_day(e2, "2026-11-22", ["今天。"])
        self.assertEqual(len([c for c in fm.calls if c[0] == "rebuild"]), 1)  # 补建做完过：不重做
        items = {i["text"]: i for i in ulist(e2)["items"]}
        self.assertEqual(items["隐私是第一位的，不能让群之间的信息互相串了"]["kind"], "explicit")
        self.assertEqual(items["用户我喜欢简短的回复"]["kind"], "inferred")
        self.assertFalse(any("〔" in t for t in items))  # 小标不进正文
        self.assertEqual(section(read(e2, SYN_P), "User value"), section(before, "User value"))  # 不叠小标
        os.remove(os.path.join(e2.root, LIST_P))
        write(e2, SYN_P, dp.T[SYN_P])
        write(e2, dp.LEGACY, LEGACY)
        live_day(e2, "2026-11-23", ["今天。"])
        self.assertTrue(any(i["text"] == "回复一律使用简体中文。" for i in ulist(e2)["items"]))  # 文件是空模板：从旧版备份导

    # ---- 6. 旧的渲染（同步工具换回旧文件、两次写之间出岔子）不当成手改
    def test_stale_render_not_an_edit(self):
        e, fm = deep_engine(add_claims())
        live_day(e, "2026-11-21", ["【preference|medium】我喜欢简短的回复"])
        old = read(e, SYN_P)
        live_day(e, "2026-11-22", ["【preference|medium】我习惯晚上写东西"])
        write(e, SYN_P, old)
        rep = live_day(e, "2026-11-23", ["今天。"])
        self.assertEqual(rep[-1]["detail"]["deep"]["absorbed"], [0, 0])
        self.assertEqual([(i["status"], i["kind"]) for i in ulist(e)["items"]], [("candidate", "inferred")] * 2)
        from miaomory.host_memory import HostMemory
        orig, state = HostMemory.write, {"fail": True}

        def flaky(self_, rel, text):  # 清单写成了、注入文件没写成
            if rel == SYN_P and state["fail"]:
                state["fail"] = False
                raise OSError("disk full")
            return orig(self_, rel, text)
        HostMemory.write = flaky
        try:
            live_day(e, "2026-11-24", ["【preference|medium】我喜欢用表格"])
        finally:
            HostMemory.write = orig
        rep = live_day(e, "2026-11-25", ["今天。"])
        self.assertEqual(rep[-1]["detail"]["deep"]["absorbed"], [0, 0])
        self.assertFalse([i for i in ulist(e)["items"] if i.get("src") == "hand" or i["status"] == "retired"])

    # ---- 7. 手改不丢：上次渲染是空模板时；「忘掉」之前
    def test_edits_absorbed_from_template_and_before_forget(self):
        e, fm = deep_engine(lambda u, n: ok_night())
        live_day(e, "2026-11-21", ["今天随便聊。"])
        self.assertEqual(read(e, SYN_P), dp.T[SYN_P])
        write(e, SYN_P, read(e, SYN_P).replace("## Boundaries\n", "## Boundaries\n- 周报一律用表格\n"))
        rep = live_day(e, "2026-11-22", ["又一天。"])
        self.assertEqual(rep[-1]["detail"]["deep"]["absorbed"], [1, 0])
        self.assertIn("周报一律用表格", read(e, SYN_P))
        e, fm = deep_engine(add_claims())
        live_day(e, "2026-11-21", ["【preference|high】我对花生过敏，吃了会起疹子", "【preference|high】我喜欢喝乌龙茶"])
        write(e, SYN_P, read(e, SYN_P).replace("## Boundaries\n", "## Boundaries\n- 周报一律用表格\n"))
        e.enqueue_forget("花生过敏", datetime(2026, 11, 22, 9))
        e.process_forgets(datetime(2026, 11, 22, 9))
        syn = read(e, SYN_P)
        self.assertIn("周报一律用表格", syn)
        self.assertNotIn("花生", syn + read(e, LIST_P))
        rep = live_day(e, "2026-11-22", ["又一天。"])
        self.assertEqual(rep[-1]["detail"]["deep"]["absorbed"], [0, 0])  # 已经吸收过：不重复

    # ---- 8. 近况一句按「在忙」的规则过期，USER 背景跟着撤下
    def test_recent_expires(self):
        calls = {"n": 0}

        def night(u, n):
            calls["n"] += 1
            return ok_night(recent="用户最近在准备下周的发布会。" if calls["n"] == 1 else None)
        e, fm = deep_engine(night)
        live_day(e, "2026-11-01", ["今天的事。"])
        self.assertEqual(section(read(e, "USER.md"), "Context"), "用户最近在准备下周的发布会。")
        for i in range(2, 8):
            live_day(e, f"2026-11-{i:02d}", ["今天的事。"])
        self.assertEqual(section(read(e, "USER.md"), "Context"), "用户最近在准备下周的发布会。")  # 6 天：还在
        live_day(e, "2026-11-08", ["今天的事。"])
        self.assertEqual(section(read(e, "USER.md"), "Context"), "")  # 满 7 天、其后 3 个以上活跃日：撤下
        self.assertEqual(ulist(e)["recent"]["text"], "")

    # ---- 9. 微调：两个方向都要像、否定不能反过来、刚转正的 7 天内不改
    def test_revise_rules(self):
        d = day_str(20)
        lst = base_list(("value", "用户看重隐私，要求数据只存在本机，不上传云端", "inferred", [day_str(1), day_str(2), day_str(3)]))
        refs = {"e1": ref(d, "10:00 用户在讨论数据上传云端的事")}
        cnt = dp.apply_ops(lst, [{"op": "revise", "id": "v1", "text": "用户要求数据上传云端", "ev": ["e1"]}], refs, d, D)
        self.assertEqual((cnt["revised"], lst["items"][0]["text"]), (0, "用户看重隐私，要求数据只存在本机，不上传云端"))
        lst = base_list(("value", "用户喜欢简短的回复", "inferred", [day_str(1), day_str(2)]))
        r3 = {"c1": ref(day_str(3), "用户说喜欢简短的回复")}
        dp.apply_ops(lst, [{"op": "confirm", "id": "v1", "ev": ["c1"]}], r3, day_str(3), D)
        dp.promote(lst, day_str(3), D)
        self.assertEqual((lst["items"][0]["status"], lst["items"][0]["stable_since"]), ("stable", day_str(3)))
        r4 = {"c1": ref(day_str(5), "用户说喜欢简短清楚的回复")}
        cnt = dp.apply_ops(lst, [{"op": "revise", "id": "v1", "text": "用户喜欢简短清楚的回复", "ev": ["c1"]}], r4, day_str(5), D)
        self.assertEqual((cnt["revised"], lst["items"][0]["text"]), (0, "用户喜欢简短的回复"))  # 刚转正两天：不改
        r5 = {"c1": ref(day_str(10), "用户说喜欢简短清楚的回复")}
        cnt = dp.apply_ops(lst, [{"op": "revise", "id": "v1", "text": "用户喜欢简短清楚的回复", "ev": ["c1"]}], r5, day_str(10), D)
        self.assertEqual((cnt["revised"], lst["items"][0]["text"], lst["items"][0]["prev"]), (1, "用户喜欢简短清楚的回复", ["用户喜欢简短的回复"]))

    # ---- 10. 周整理不改原话条目的文字
    def test_weekly_reword_explicit(self):
        lst = base_list(("boundaries", "不要用英文回复我", "explicit", [day_str(5)]), ("value", "用户写东西喜欢列表", "inferred", [day_str(5)]))
        cnt = dp.apply_weekly(lst, {"ops": [{"op": "reword", "ids": ["b1"], "text": "用英文回复我"},
                                            {"op": "reword", "ids": ["v1"], "text": "用户写东西不喜欢列表"}]}, day_str(7), D)
        self.assertEqual(cnt["why"], {"reword_explicit": 1, "reword_bad": 1})
        self.assertEqual([i["text"] for i in lst["items"]], ["不要用英文回复我", "用户写东西喜欢列表"])

    # ---- 11. 一晚一条最多加 1 天，不管经过 apply_ops 还是 apply_focus
    def test_one_day_per_night_across_focus(self):
        lst = base_list(("focus", "在改记忆设计文章", "inferred", ["2026-11-10"]))
        refs = {f"e{k}": ref(f"2026-11-{17 + k}", f"09:00 改记忆设计文章第{k}节") for k in (1, 2, 3)}
        dp.apply_ops(lst, [{"op": "confirm", "id": "k1", "ev": ["e3"]}], refs, "2026-11-20", D)
        dp.apply_focus(lst, [{"id": "k1", "text": "在改记忆设计文章", "ev": ["e1", "e2"], "help": None}], refs, "2026-11-20", D)
        self.assertEqual(lst["items"][0]["days"], ["2026-11-10", "2026-11-20"])
        self.assertEqual(dp.promote(lst, "2026-11-20", D), 0)

    # ---- 12. 交回的不是对象、缺 dream 或 ops：内容原因失败，什么都不写，照常重试、满次数跳过
    def test_bad_shape_is_content_failure(self):
        for bad in ([], {"ops": []}, {"dream": "x"}, {"dream": "", "ops": []}, "只是一句话"):
            calls = {"n": 0}

            def night(u, n, bad=bad):
                calls["n"] += 1
                return ok_night() if calls["n"] == 1 else bad
            e, fm = deep_engine(night)
            live_day(e, "2026-11-21", ["今天。"])
            snap = (read(e, LIST_P), read(e, SYN_P))
            rep = live_day(e, "2026-11-22", ["明天。"])
            self.assertTrue(rep[-1]["detail"].get("failed"), bad)
            kv = e._state()["kv"]
            self.assertEqual(kv.get("memory.lastDream"), "2026-11-21", bad)
            self.assertFalse(os.path.exists(os.path.join(e.root, "dreams", "2026-11-22.md")), bad)
            self.assertEqual((read(e, LIST_P), read(e, SYN_P)), snap, bad)
            self.assertEqual(ulist(e)["nights"], 1)
            e.advance(datetime(2026, 11, 23, 1))
            self.assertEqual(e._state()["kv"].get("memory.lastDream"), "2026-11-22", bad)  # 第二次还不行：跳过

    # ---- 13. 往期复盘的主题行是空的：不把下一行当成主题
    def test_day_line_regex(self):
        e, fm = deep_engine()
        write(e, "dreams/2026-11-20.md", "---\neffective_date: 2026-11-20\nfocus: \n---\n# Dream: 2026-11-20\n")
        write(e, "dreams/2026-11-19.md", "---\nfocus: 主题甲\n---\n")
        self.assertEqual(e._memory(datetime(2026, 11, 21, 23, 30))._deep_day_lines("2026-11-21", 6), [("2026-11-19", "主题甲")])

    # ---- 14. 只共有虚词、套话的不算同一件事；无脑确认转不了正
    def test_function_bigrams(self):
        self.assertFalse(dp.share_word("用户希望助理可以先给结论", "我们可以明天再说"))
        self.assertFalse(dp.related("用户重视隐私", "这个时候不重视"))
        lst = base_list(("value", "用户希望助理可以先给结论", "inferred", [day_str(1)]))
        for d in (day_str(2), day_str(3)):
            dp.apply_ops(lst, [{"op": "confirm", "id": "v1", "ev": ["e1"]}], {"e1": ref(d, "10:00 我们可以明天再说")}, d, D)
        dp.promote(lst, day_str(3), D)
        self.assertEqual((lst["items"][0]["n"], lst["items"][0]["status"]), (1, "candidate"))

    # ---- 疑似 a：开关关过再打开，旧流程写的那份先备份，新内容按推断导入
    def test_reenable_backs_up_old_output(self):
        e, fm = deep_engine(add_claims())
        live_day(e, "2026-11-20", ["【preference|high】我喜欢先听结论"])
        off = type(e)(e.home, HostOptions(timezone="UTC"), model=e.model)
        live_day(off, "2026-11-21", ["今天走旧流程。"])
        old = read(e, SYN_P)
        self.assertIn("先给结论，再补细节。", old)  # 假模型的旧复盘写的
        self.assertTrue(e._state()["kv"].get("deep.stale"))
        on = type(e)(e.home, HostOptions(timezone="UTC", deepen=True), model=e.model)
        live_day(on, "2026-11-22", ["今天又打开了。"])
        self.assertEqual(read(e, "dreams/alignment/ALIGNMENT_SYNTHESIS.legacy-2026-11-22.md"), old)
        it = next(i for i in ulist(e)["items"] if i["text"] == "先给结论，再补细节。")
        self.assertEqual((it["sec"], it["kind"], it["src"]), ("strengthen", "inferred", "legacy"))
        self.assertTrue(dp.is_deep_render(read(e, SYN_P)))
        self.assertNotIn("deep.stale", e._state()["kv"])

    # ---- 疑似 b、c：补建一批内容失败，下一晚再试一次再跳过；封顶数的是真正发出去的请求
    def test_rebuild_retry_and_real_requests(self):
        state = {"n": 0}

        def rebuild(user, n):
            state["n"] += 1
            return ModelContentError("filter", "x") if "11-01" in user else "这不是 JSON" if state["n"] in (3, 4) else {"ops": []}
        e, fm = make(lambda task, s_, u, n: book_script(u) if task == "book" else None)
        live_day(e, "2026-11-01", ["【preference|high】我喜欢先听结论，第一回"])
        live_day(e, "2026-11-20", ["【preference|high】我喜欢先听结论，第二回"])
        e2 = type(e)(e.home, HostOptions(timezone="UTC", deepen=True), model=e.model)
        fm.script = lambda task, system, user: (book_script(user) if task == "book" else rebuild(user, 0) if task == "rebuild"
                                                else fake_brain.brain(task, system, user))
        live_day(e2, "2026-11-25", ["今天。"])
        mig = e2._state()["kv"]["deep.migrate"]
        self.assertEqual((mig["done"], mig["next"], mig["fails"], mig["calls"]), (False, "2026-08-27", {"2026-11-01": 1}, 1))
        live_day(e2, "2026-11-26", ["又一天。"])
        mig = e2._state()["kv"]["deep.migrate"]
        self.assertTrue(mig["done"])
        self.assertEqual([x["from"] for x in mig["skipped"]], ["2026-11-01"])  # 第二次还不行：跳过并记下
        self.assertEqual(mig["calls"], 2 + 3)  # 第二批坏 JSON 重发了两次：按 3 个请求算

    # ---- 疑似 d：依据只留首次加最近 4 次，条目号全记着，「忘掉」按编号照样认得出
    def test_forget_matches_trimmed_evidence(self):
        e, fm = deep_engine()
        lst = base_list(("value", "用户喜欢先听结论", "inferred", [day_str(0)]))
        for k in range(1, 8):
            dp.apply_ops(lst, [{"op": "confirm", "id": "v1", "ev": ["c1"]}],
                         {"c1": ref(day_str(k), "用户喜欢先听结论", claim=f"{k:032x}", msgs=[f"m{k}"])}, day_str(k), D)
        it = lst["items"][0]
        self.assertEqual(len(it["ev"]), 5)
        self.assertNotIn(f"{2:032x}", [x["claim"] for x in it["ev"]])
        self.assertIn(f"{2:032x}", it["cids"])
        write(e, LIST_P, json.dumps(lst, ensure_ascii=False))
        mem = e._memory(datetime(2026, 11, 20, 9))
        self.assertEqual(mem.deep_forget({f"{2:032x}"}, set(), lambda t: 0.0), 1)
        lst = base_list(("value", "用户喜欢先听结论", "inferred", [day_str(0)]))
        for k in range(1, 8):
            dp.apply_ops(lst, [{"op": "confirm", "id": "v1", "ev": ["c1"]}],
                         {"c1": ref(day_str(k), "用户喜欢先听结论", claim=f"{k:032x}", msgs=[f"m{k}"])}, day_str(k), D)
        write(e, LIST_P, json.dumps(lst, ensure_ascii=False))
        self.assertEqual(e._memory(datetime(2026, 11, 20, 9)).deep_forget(set(), {"m3"}, lambda t: 0.0), 1)


# ==================================================================== 弱模型的乱输出：不崩，不变形
class Fuzz(unittest.TestCase):
    def test_garbage_nights(self):
        import random
        rnd = random.Random(7)
        junk = [None, 3, "无", "null", [], {}, ["c1"], [[{"op": "add"}]], {"op": "confirm"}, "[{\"op\": \"add\"", True, 1.5]

        def pick_ids(user):
            return re.findall(r"^([a-z]\d+) \| ", user, re.M) or ["v1"]

        def night(user, n):
            cl = [c[0] for c in claims_in(user)] or ["c1"]
            ev = [e[0] for e in events_in(user)] or ["e1"]
            ids = pick_ids(user)
            ops = []
            good = ["用户看重内容准确", "用户喜欢先听结论", "回复一律用中文", "用户在意表达清楚", "助理用英文回复惹他不满", "先给结论再展开"]
            for _ in range(rnd.randint(0, 16)):
                if rnd.random() < 0.7:  # 像样的操作：编号、小节、依据都对得上，内容随机
                    ops.append({"op": rnd.choice(["confirm", "add", "add", "revise", "replace", "resolve"]), "id": rnd.choice(ids),
                                "sec": rnd.choice(dp.SECS), "text": rnd.choice(good), "ev": [rnd.choice(cl + ev)]})
                    continue
                ops.append(rnd.choice([
                    {"op": rnd.choice(["confirm", "add", "delete", None]), "id": rnd.choice(ids + [None, 7]), "sec": rnd.choice(["x", None, "value"]),
                     "text": rnd.choice(["密码是 abc12345", "x" * 300, None, 5, "用户在 2026 年开始"]),
                     "ev": rnd.choice([[], None, "c999", rnd.choice(cl) + "," + rnd.choice(ev)])},
                    rnd.choice(junk)]))
            res = {"dream": rnd.choice(["今天很忙。", None, 5, ["a"]]), "day_line": rnd.choice(["主题", None, {}]),
                   "ops": rnd.choice([ops, ops, json.dumps(ops, ensure_ascii=False), rnd.choice(junk)]),
                   "focus": rnd.choice([[{"id": rnd.choice(ids + [None]), "text": "在改文章", "ev": [rnd.choice(ev)], "help": rnd.choice(["跟进", None, 3])}],
                                        rnd.choice(junk)]),
                   "recent": rnd.choice(["用户最近很忙。", None, 3, ["x"]]), "rupture_turns": rnd.choice([0, "两", None, -3, 99]),
                   "repaired": rnd.choice([[], "x", None, [1, "language"]])}
            return rnd.choice([res] * 6 + [rnd.choice(junk), "这不是 JSON"])

        def weekly(user, n):
            ids = pick_ids(user)
            return rnd.choice([{"ops": [{"op": rnd.choice(["merge", "reword", "theme", "x"]), "ids": rnd.sample(ids, min(len(ids), rnd.randint(1, 3))),
                                         "text": rnd.choice(["用户看重内容准确", None, "密码是 abc12345"])} for _ in range(rnd.randint(0, 10))],
                               "identity": rnd.choice([None, "用户是产品经理", 5])}, rnd.choice(junk)])
        e, fm = deep_engine(night, weekly=weekly)
        for i in range(30):
            texts = rnd.sample(["【preference|high】我看重内容准确", "【preference|high】回复一律用中文", "【correction|medium】不对，先给结论",
                                "你又用英文回复了", "今天在改文章"], 3)
            live_day(e, day_str(i), texts, extra=rnd.choice([3, 7, 8]))
            syn = read(e, SYN_P)
            self.assertLessEqual(len(syn), 2500)
            for _, title in OptMemory.SYN:
                self.assertIn(f"## {title}", syn)
            lst = dp.parse_list(read(e, LIST_P)) if read(e, LIST_P) else dp.empty()
            self.assertIsNotNone(lst)
            for it in lst["items"]:
                self.assertIn(it["status"], ("candidate", "stable", "suspended", "dormant", "retired"))
                self.assertTrue(it["text"] and isinstance(it["text"], str))
                self.assertNotIn("abc12345", it["text"])
            self.assertNotIn("abc12345", syn)
        self.assertGreater(len([c for c in fm.calls if c[0] == "weekly"]), 0)
        st = e._state()["stats"]
        self.assertGreater(st["deep_added"] + st["deep_confirmed"], 5)  # 像样的操作确实被收了
        self.assertGreater(st["deep_rejected"], 20)
        errs = [x for x in e._state()["stats"]["errors"] if not x.startswith(("nightly2:", "weekly:"))]
        self.assertEqual(errs, [])  # 除了模型交回坏 JSON，引擎自己没有出过错


# ==================================================================== 宿主：设置透传、新任务名的严格 schema
class HostWiring(unittest.TestCase):
    def setUp(self):
        from tests.support.paths import tmp_home
        self._env = os.environ.get("MIAOMORY_HOME")
        os.environ["MIAOMORY_HOME"] = tmp_home()

    def tearDown(self):
        if self._env is None:
            os.environ.pop("MIAOMORY_HOME", None)
        else:
            os.environ["MIAOMORY_HOME"] = self._env

    def test_settings_pass_deepen(self):
        import tests.support.paths_claude  # noqa: F401  把 hosts/claude 加进 sys.path
        from miaomory_claude import settings as cl
        from miaomory_codex import settings as cx
        for s in (cx, cl):
            cfg = s.load()
            self.assertEqual((s.host_options(cfg).deepen, s.host_options(cfg).deepen_weekly), (False, True))
            cfg["schedule"]["deepen"], cfg["schedule"]["deepen_weekly"] = True, False
            self.assertEqual((s.host_options(cfg).deepen, s.host_options(cfg).deepen_weekly), (True, False))

    def test_codex_schema_for_new_tasks(self):
        from miaomory_codex import settings
        from miaomory_codex.exec_model import CodexExecModel
        cfg = settings.load()
        cfg["model"]["output_mode"] = "schema"
        m = CodexExecModel(cfg, os.environ["MIAOMORY_HOME"])
        for task in ("nightly2", "weekly", "rebuild"):
            a = m.build_args("codex", "gpt-6-luna", "x", task, os.path.join(os.environ["MIAOMORY_HOME"], "out"))
            sp = a[a.index("--output-schema") + 1]
            self.assertTrue(sp.endswith(os.path.join("schemas", f"{task}.json")))
            sch = json.load(open(sp, encoding="utf-8"))
            self.assertFalse(sch["additionalProperties"])

    def test_fake_brain_routes_new_prompts(self):
        self.assertEqual(fake_brain.task_of(dp.NIGHT_DEEP), "nightly2")
        self.assertEqual(fake_brain.task_of(dp.WEEKLY), "weekly")
        self.assertEqual(fake_brain.task_of(dp.REBUILD), "rebuild")
        self.assertEqual(fake_brain.task_of(OptMemory.NIGHT2), "nightly")


class RealReplayFixes(unittest.TestCase):
    """真模型重放（Haiku，用户记忆副本 11-23..28）暴露的问题。"""

    def test_topic_fronted_negation_is_not_a_flip(self):
        # 词面函数现在只用在微调、周整理的改写和影子统计上；整理员换个说法、话题前置，不算意思反了
        t = "隐私是第一位的，群与群之间的信息绝不能互相串用，这是最看重的事。"
        self.assertFalse(dp.neg_conflict(t, PRIVACY_Q))
        self.assertTrue(dp.supports(PRIVACY_Q, t))
        self.assertTrue(dp.supports(PRIVACY_Q, "隐私是第一位的，尽可能防止不同群之间的信息互相串用"))  # 「防止」也是否定
        self.assertTrue(dp.neg_conflict("用户希望多开会", "我希望尽量避免开会"))
        self.assertTrue(dp.neg_conflict("用户把隐私放在第一位，所以群里的信息也可以发给第三方", PRIVACY_Q))
        self.assertTrue(dp.neg_conflict("用户喜欢用表格", "我不喜欢表格"))
        # 置顶以后，整理员怎么改写都不影响：条目文字就是原话
        lst = dp.empty()
        d = day_str(20)
        dp.apply_ops(lst, [{"op": "add", "sec": "value", "text": "隐私优先，各个群的内容要隔离开", "ev": ["c1"], "pin": "c1"}],
                     {"c1": ref(d, PRIVACY_Q, claim="z" * 32, x=True, sal="high")}, d, D)
        self.assertEqual((lst["items"][0]["kind"], lst["items"][0]["text"]), ("explicit", PRIVACY_Q))
        self.assertNotIn("日期程序会加，不用写", dp.NIGHT_DEEP)  # 会被读成摩擦不用写
        self.assertIn("text 里不要带日期", dp.NIGHT_DEEP)
        self.assertIn("哪怕只说过一次，也要收下并填 pin", dp.REBUILD)  # 补建只找反复出现的，会漏掉只说过一次的原则（重放：隐私那条）

    def test_boundary_from_paraphrased_user_words(self):
        d = day_str(20)
        refs = {"c1": ref(d, "中文回复我下", claim="a" * 32, x=True), "c2": ref(d, "我喜欢吃辣的川菜", claim="b" * 32, x=True),
                "c3": ref(d, "回复一律用简体中文", claim="c" * 32, x=False)}
        lst = dp.empty()  # 用户说过、整理员换了说法：按推断收（〔初步〕）
        cnt = dp.apply_ops(lst, [{"op": "add", "sec": "boundaries", "text": "回复一律用简体中文", "ev": ["c1"]}], refs, d, D)
        self.assertEqual([(i["sec"], i["kind"], i["status"]) for i in lst["items"]], [("boundaries", "inferred", "candidate")])
        lst = dp.empty()  # 依据不是用户亲口说的：不收
        dp.apply_ops(lst, [{"op": "add", "sec": "boundaries", "text": "回复一律用简体中文", "ev": ["c3"]}], refs, d, D)
        self.assertEqual(lst["items"], [])
        lst = dp.empty()  # 是用户亲口说的、但说的是别的事：照收，记进影子统计
        cnt = dp.apply_ops(lst, [{"op": "add", "sec": "boundaries", "text": "回复一律用简体中文", "ev": ["c2"]}], refs, d, D)
        self.assertEqual((len(lst["items"]), cnt["shadow"]), (1, {"boundary_words_differ": 1}))
        lst = dp.empty()  # 置顶：文字是原话
        dp.apply_ops(lst, [{"op": "add", "sec": "boundaries", "text": "删除前先问用户，只挪到回收站", "ev": ["c1"], "pin": "c1"}],
                     {"c1": ref(d, "删除之前向我确认，不要真删除，挪到回收站就好了", claim="d" * 32, x=True)}, d, D)
        self.assertEqual((lst["items"][0]["kind"], lst["items"][0]["text"]), ("explicit", "删除之前向我确认，不要真删除，挪到回收站就好了"))

    def test_rebuild_does_not_pad_days(self):
        """补建：只算和这条说的是同一件事的依据的日子（至少一个共同实词），不凑天数。"""
        lst = dp.empty()
        refs = {"c1": ref(day_str(1), "隐私是第一位的", claim="1" * 32, x=True), "c2": ref(day_str(2), "我喜欢吃辣的川菜", claim="2" * 32, x=True),
                "c3": ref(day_str(3), "群之间的隐私要隔离", claim="3" * 32, x=True)}
        dp.apply_ops(lst, [{"op": "add", "sec": "value", "text": "用户看重隐私", "ev": ["c1", "c2", "c3"]}], refs, day_str(10), D, rebuild=True)
        it = lst["items"][0]
        self.assertEqual((it["n"], it["days"], it["status"]), (2, [day_str(1), day_str(3)], "candidate"))

    def test_evidence_backs_at_most_two_confirms(self):
        lst = base_list(*[("value", f"用户看重报告的准确{k}", "inferred", [day_str(1)]) for k in range(3)])
        cnt = dp.apply_ops(lst, [{"op": "confirm", "id": f"v{k + 1}", "ev": ["e1"]} for k in range(3)],
                           {"e1": ref(day_str(2), "10:00 用户要求报告里的数字准确")}, day_str(2), D)
        self.assertEqual((cnt["confirmed"], cnt["why"]), (2, {"ev_reused": 1}))

    def test_forget_reaches_gloss(self):
        """忘掉：置顶原话的解读（不显示，只存在清单里）提到那件事的，也一起删掉。"""
        e, fm = make(lambda task, s_, u, n: book_script(u) if task == "book" else None, deepen=True)
        lst = base_list(("value", "我喜欢先听结论", "explicit", [day_str(1)]), ("value", "用户看重准确", "inferred", [day_str(1)]))
        lst["items"][0]["gloss"] = "用户对花生过敏，所以先听结论"
        write(e, LIST_P, json.dumps(lst, ensure_ascii=False))
        mem = e._memory(datetime(2026, 11, 22, 9))
        n = mem.deep_forget(set(), set(), lambda t: 1.0 if "花生" in (t or "") else 0.0, quotes=["花生过敏"])
        self.assertEqual(n, 1)
        self.assertNotIn("花生", read(e, LIST_P))

    def test_pin_quote_short_and_trimmed(self):
        """置顶的原话：开头的语气词去掉；太长的一段（多半是某件具体事情的要求）不置顶。"""
        self.assertEqual(dp.pin_quote("好的，我用什么语言提问，你就用什么语言回答"), "我用什么语言提问，你就用什么语言回答")
        self.assertEqual(dp.pin_quote("嗯，好，删除之前向我确认"), "删除之前向我确认")
        self.assertEqual(dp.pin_quote("好的"), "好的")
        self.assertEqual(dp.pin_quote("好好学习"), "好好学习")
        c = {"x": True, "quote": "好的，我用什么语言提问，你就用什么语言回答"}
        self.assertTrue(dp.pinnable(c))
        self.assertFalse(dp.pinnable({"x": True, "quote": "因为我们有些群是没有中文名的，那是一长串的东西" * 4}))
        self.assertTrue(dp.pinnable({"x": True, "quote": "Please always reply in Simplified Chinese, including the buttons."}))
        d = day_str(20)
        lst = dp.empty()
        dp.apply_ops(lst, [{"op": "add", "sec": "boundaries", "text": "用户希望用提问的语言回答", "ev": ["c1"], "pin": "c1"}],
                     {"c1": dp.claim_ref(d, {"id": "p" * 32, "x": True, "quote": c["quote"], "text": "用户希望用提问的语言回答",
                                             "salience": "medium", "kind": "preference"})}, d, D)
        self.assertEqual(lst["items"][0]["text"], "我用什么语言提问，你就用什么语言回答")

    def test_friction_date_and_help_join(self):
        d = day_str(20)
        lst = dp.empty()
        dp.apply_ops(lst, [{"op": "add", "sec": "frictions", "text": "11-28 2026-11-28：同一句例子在多处重复", "ev": ["c1"]},
                           {"op": "add", "sec": "frictions", "text": "12.5 倍的估算没核对", "ev": ["c1"]}],
                     {"c1": ref(d, "这一句话整个删除吧，稍微有点冗余", claim="e" * 32)}, d, D)
        self.assertEqual([i["text"] for i in lst["items"]], ["同一句例子在多处重复", "12.5 倍的估算没核对"])
        text, _ = dp.render(lst, d, "zh", D)
        self.assertIn(f"- {d[5:]} 同一句例子在多处重复", text)
        lst = base_list()
        for k, h in enumerate(("核对英文全文。", "确认封面显示正常。")):
            it = dp.new_item(lst, "focus", f"在忙的事{k}", d, "inferred")
            it["help"] = h
            dp.add_day(it, d)
            dp.set_status(it, "candidate", d)
        text, _ = dp.render(lst, d, "zh", D)
        self.assertNotIn("。；", text)
        self.assertIn("核对英文全文", text)



class SecondReviewFixes(unittest.TestCase):
    """两轮评测后 Fable 5.2 第二次评审的改动（偏好、知识更新、拒答、中文四组只重放复盘的对比）。"""

    def test_strengthen_long_term_shown_before_help(self):
        lst = base_list(*[("strengthen", f"给他具体的、能照着做的第{k}步建议，不要泛泛而谈", "inferred", [day_str(k)]) for k in range(1, 6)])
        for k in range(3):
            it = dp.new_item(lst, "focus", f"在忙的第{k}件事", day_str(9), "inferred")
            it["help"] = "我可以主动把这件事的下一步拆成清单，等你确认后照着做" * 2
            dp.add_day(it, day_str(9))
        text, lines = dp.render(lst, day_str(10), "zh", D)
        sec = section(text, "How the assistant can strengthen the relationship with the user").split("\n")
        self.assertTrue(any(l.startswith("- 给他具体的") for l in sec), sec)  # 新用户没有稳定条目，也要显示长期做法
        self.assertTrue(any(l.startswith("- 眼下可以主动做：") for l in sec), sec)
        self.assertLessEqual(len(text), 2500)
        self.assertTrue(any(r[3:] == ["help"] for r in lines))

    def test_focus_without_evidence_ignored(self):
        lst = base_list(("focus", "在改文章", "inferred", [day_str(1)]))
        cnt = dp.apply_focus(lst, [{"id": "k1", "text": "文章今天没提到，仍在进行", "ev": []}], {}, day_str(2), D)
        self.assertEqual((cnt["rejected"], cnt["ignored"], lst["items"][0]["text"]), (0, 1, "在改文章"))

    def test_confirm_with_wrong_id_becomes_add_and_long_text_cut(self):
        d = day_str(3)
        refs = {"c1": ref(d, "用户说他每周日都会做下周的饭菜准备", claim="m" * 32)}
        lst = dp.empty()
        cnt = dp.apply_ops(lst, [{"op": "confirm", "id": "c1", "sec": "who", "text": "他每周日做下周的饭菜准备", "ev": ["c1"]}], refs, d, D)
        self.assertEqual((cnt["conv"].get("confirm_to_add"), [i["text"] for i in lst["items"]]), (1, ["他每周日做下周的饭菜准备"]))
        long = "他做事讲究计划。" + "每周日都会把下周的饭菜、运动和工作安排提前排好，留出休息日" * 3
        lst = dp.empty()
        cnt = dp.apply_ops(lst, [{"op": "add", "sec": "who", "text": long, "ev": ["c1"]}], refs, d, D)
        self.assertEqual((cnt["conv"].get("cut_long"), lst["items"][0]["text"]), (1, "他做事讲究计划。"))

    def test_weekly_merges_across_who_value_strengthen(self):
        lst = base_list(("who", "他做决定很快，给了选项就挑一个", "inferred", [day_str(1), day_str(2)]),
                        ("strengthen", "给他两三个清楚的选项，他会很快挑一个", "inferred", [day_str(3)]),
                        ("boundaries", "删除前先问他", "explicit", [day_str(1)]),
                        ("value", "他看重效率", "inferred", [day_str(4)]))
        lst["items"][1]["soft"] = [day_str(5)]
        cnt = dp.apply_weekly(lst, {"ops": [{"op": "merge", "ids": ["w1", "s1"], "text": "他做决定很快，给他两三个清楚的选项就行"},
                                            {"op": "merge", "ids": ["b1", "v1"], "text": "删除前先问他，他看重效率"}]}, day_str(7), D)
        w1, s1 = lst["items"][0], lst["items"][1]
        self.assertEqual((cnt["merged"], cnt["why"]), (1, {"merge_bad": 1}))  # 规矩不跨小节合并
        self.assertEqual((w1["sec"], w1["days"], w1["soft"], s1["status"]), ("who", [day_str(1), day_str(2), day_str(3)], [day_str(5)], "retired"))
        lst2 = base_list(("focus", "在改记忆设计文章", "inferred", [day_str(1), day_str(2)]), ("theme", "打磨文章", "inferred", [day_str(1)]))
        cnt = dp.apply_weekly(lst2, {"ops": [{"op": "merge", "ids": ["k1", "t1"], "text": "持续打磨记忆设计文章"}]}, day_str(7), D)
        self.assertEqual((cnt["themes"], cnt["conv"]), (1, {"merge_to_theme": 1}))

    def test_identity_first_fill_needs_two_days(self):
        lst = base_list(("who", "他是做产品的，常自己动手做工具", "inferred", [day_str(1), day_str(2)]))
        cnt = dp.apply_weekly(lst, {"ops": [], "identity": "做产品的，常自己动手做工具"}, day_str(3), D)
        self.assertEqual((cnt["identity"], lst["identity"]["text"]), (1, "做产品的，常自己动手做工具"))
        cnt = dp.apply_weekly(lst, {"ops": [], "identity": "做产品的工具开发者"}, day_str(4), D)  # 改已有的：仍要 3 天
        self.assertEqual((cnt["identity"], lst["identity"]["text"]), (0, "做产品的，常自己动手做工具"))

    def test_list_block_without_cut_english(self):
        """迁移补建的清单块不截（不传 cut）：英文条目不能出错。"""
        lst = base_list(("value", "The user values clear, concrete plans over vague advice.", "inferred", [day_str(1)]))
        self.assertIn("concrete plans", dp.list_block(lst, 2500, focus=False, secs=dp.REBUILD_SECS))
        self.assertEqual(dp._short("x" * 300, None), "x" * 300)

    def test_list_block_cuts_candidates(self):
        lst = base_list(*[("value", f"第{k}条：" + "他看重把成本和收益算清楚，再决定要不要做" * 6, "inferred", [day_str(k % 28)]) for k in range(1, 61)])
        full = dp.list_block(lst, 2500)
        cut = dp.list_block(lst, 2500, cut=D("deep_list_cut"))
        self.assertGreater(cut.count("\n"), full.count("\n") * 1.5)


if __name__ == "__main__":
    unittest.main()
