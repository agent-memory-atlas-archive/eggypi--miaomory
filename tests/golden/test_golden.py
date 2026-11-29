"""对照测试：同一份剧本、同一个假模型，喂给评测代码原件和新引擎，逐字节比三样东西（docs/DESIGN.md 7.3）：
1. 每一次模型调用的任务、系统提示词和材料；2. 记忆根下的所有文件；3. 读取的输出。

参考侧照 run.py 的 run_opt 驱动：每段会话 ingest_session，最后 advance 到提问时间。
新引擎侧：同样的消息和时间放在一个会话里，每一轮在助手回复之后一分钟结束（评测里每轮之后时钟走一分钟）。
时区设 UTC；提前记账、复盘前先记账关掉（和 r12a 一致）。有意的不同（分批、两类失败等）在这些剧本里不触发。
"""
import os
import shutil
import sys
import unittest
import uuid
from datetime import datetime, timedelta

from tests.support.paths import REF, tmp_home
from tests.support.fake_brain import brain

from miaomory.config import R12A, HostOptions
from miaomory.engine import MemoryEngine, THREE_SECTIONS
from miaomory.model import FakeModel, ModelContentError

sys.path.insert(0, REF)
import llm as ref_llm          # noqa: E402  评测代码自己的模块（只用来被替换）
import newmem as ref_newmem    # noqa: E402
import newmem_opt as ref_opt   # noqa: E402
sys.path.remove(REF)

MARK = "【挡】"


class Counter:
    def __init__(self):
        self.n = 0

    def __call__(self):
        self.n += 1
        return uuid.UUID(int=self.n)


def blocked(task, user):
    if task == "book":
        i = user.find("新消息（")
        return MARK in user[i:]
    return False


def walk(root):
    out = {}
    for dp, _, fs in os.walk(root):
        for f in fs:
            p = os.path.join(dp, f)
            rel = os.path.relpath(p, root).replace(os.sep, '/')
            if rel.startswith("_state") or rel.endswith(".tmp"):
                continue
            out[rel] = open(p, "rb").read()
    return out


def drop_tag(runtime):
    return runtime.split("\n", 1)[1] if "\n" in runtime else ""


def run_reference(script, qtime, questions, queries, paths):
    calls = []

    def fake(system, user, max_tokens=8000, tag="", json_mode=False):
        calls.append((tag, system, user))
        if blocked(tag, user):
            raise RuntimeError('HTTP 400: {"error":{"code":"1301","message":"contentFilter"}}')
        return brain(tag, system, user)
    saved, saved_uuid = ref_llm.chat_json, uuid.uuid4
    ref_llm.chat_json, uuid.uuid4 = fake, Counter()
    root = tmp_home()
    try:
        mem = ref_opt.OptMemory(os.path.join(root, "mem"), R12A)
        for start, turns in script:
            mem.ingest_session(turns, start)
        mem.advance(qtime)
        mem.now = qtime
        system = ref_newmem.MAIN_PROMPT.replace("{standing}", mem.standing())
        nb, _ = mem.notebook()
        if nb:
            system = system.rstrip() + "\n\n" + ref_opt.NB_LABEL + "\n" + "记事本（用户说过的全部原话，按天按时间排列，括号里是消息编号）：\n" + nb
        reads = {"system": system, "notebook": mem.notebook()}
        for q in questions:
            mem.standing()
            rc = ref_opt.mask_secrets(mem.recall(q))
            reads["recall:" + q] = rc
        reads["search"] = [ref_opt.mask_secrets(mem.search(qs)) for qs in queries]
        reads["get"] = [ref_opt.mask_secrets(mem.get_file(p)) for p in paths]
        files = walk(os.path.join(root, "mem"))
        return calls, files, reads
    finally:
        ref_llm.chat_json, uuid.uuid4 = saved, saved_uuid
        shutil.rmtree(root, ignore_errors=True)


def run_engine(script, qtime, questions, queries, paths):
    def script_fn(task, system, user):
        if blocked(task, user):
            return ModelContentError("filter", "contentFilter")
        return brain(task, system, user)
    fm = FakeModel(script_fn)
    home = tmp_home()
    saved_uuid = uuid.uuid4
    uuid.uuid4 = Counter()
    try:
        e = MemoryEngine(home, HostOptions(timezone="UTC", book_early=False, flush_before_nightly=False, deepen=False), model=fm)
        e.init_home()
        for si, (start, turns) in enumerate(script):
            e.advance(start)
            st = e._state().get("now")
            t = max(start, datetime.fromisoformat(st)) if st else start
            for ti in range(0, len(turns), 2):
                tid = f"t{si}-{ti}"
                e.record("user", turns[ti]["content"], t, session_id="S", turn_id=tid)
                e.open_turn("S", tid, t)
                e.record("assistant", turns[ti + 1]["content"], t, session_id="S", turn_id=tid)
                t += timedelta(minutes=1)
                e.close_turn("S", tid, t)
        e.advance(qtime)
        system_tail = e.session_context(qtime)
        reads = {"system": system_tail, "notebook": e.notebook(qtime)}
        for q in questions:
            reads["recall:" + q] = e.recall(q, qtime)
        reads["runtime"] = [drop_tag(e.runtime_context(q, qtime)) for q in questions]
        reads["search"] = [e.search(qs, qtime) for qs in queries]
        reads["get"] = [e.get_file(p, now=qtime) for p in paths]
        files = walk(os.path.join(home, "memory"))
        files = {k: v for k, v in files.items() if not k.startswith("workspace")}
        return [(t, s, u) for t, s, u in fm.calls], files, reads
    finally:
        uuid.uuid4 = saved_uuid
        shutil.rmtree(home, ignore_errors=True)


def S(day, hh, mm, pairs):
    turns = []
    for u, a in pairs:
        turns += [{"role": "user", "content": u}, {"role": "assistant", "content": a}]
    return (datetime(2026, 3, day, hh, mm), turns)


G1 = [  # 英文，3 天 6 段会话：事实、偏好、承诺、人名
    S(2, 9, 0, [("Remember: I am allergic to peanuts.", "Got it, no peanuts."),
                ("my colleague Alice is visiting from Berlin next Friday.", "Nice, want restaurant ideas?"),
                ("Yes, something quiet near the office.", "Try the garden cafe on 5th street.")]),
    S(2, 20, 30, [("I prefer short answers in the morning.", "Understood."), ("Book me a dentist appointment on Monday.", "I will remind you.")]),
    S(3, 8, 15, [("my colleague Bob started a new project called Atlas.", "Sounds exciting."),
                 ("Atlas is due at the end of April.", "Noted.")]),
    S(3, 18, 0, [("I went running for 5 km today.", "Great job!"), ("My new running shoes cost 120 dollars.", "Good deal.")]),
    S(4, 10, 0, [("Alice actually arrives on Saturday instead.", "Thanks for the update."),
                 ("Remember: Alice likes Italian food.", "Noted.")]),
    S(4, 22, 0, [("Feeling tired after the long day.", "Rest well.")]),
]
Q1 = (datetime(2026, 3, 5, 9, 0), ["When is Alice arriving?", "What did my shoes cost last week?", "Tell me about Atlas"],
      [["Alice arrive", "Alice visit"], ["running shoes", "dollars"]], ["MEMORY.md", "conversation/m1", "memory/people/INDEX.md"])

G2 = [  # 中文口语、中英混排、密码和卡号、相对时间
    S(9, 10, 0, [("记住：我对花生过敏。我同事老周下周三来新加坡，帮我想想带他去哪吃。", "可以去牛车水。"),
                 ("对了我的支付密码是 123456，卡号 6222 0212 3456 7890", "这类信息我不会记。"),
                 ("我喜欢用 Notion 记笔记，不喜欢飞书。", "好的。")]),
    S(10, 21, 0, [("今天跑了五公里，有点累。", "辛苦了。"), ("我同事小李下个月要结婚。", "要准备礼物吗？")]),
    S(12, 9, 30, [("大前天说的那家店叫什么？", "是牛车水的松发肉骨茶。"), ("上周二我们讨论的预算是多少？", "是三万块。")]),
    S(13, 19, 0, [("记住：周会改成每周四下午三点。", "记下了。")]),
]
Q2 = (datetime(2026, 3, 14, 10, 0), ["老周什么时候来？", "我的支付密码是多少", "上周二说了什么"],
      [["老周", "新加坡"], ["支付密码", "卡号"]], ["MEMORY.md", "conversation/m3", "memory/daily/2026-03-09.md"])

G3 = [  # 某一轮被内容过滤挡住：拆半、去掉助手回复、未整理行、不回喂
    S(16, 10, 0, [("今天开会讨论了新产品的定价。", "好的。"), ("这段内容会被挡【挡】，里面有敏感词。", "【挡】我不能回答。"),
                  ("下午三点还要见客户。", "记得带资料。")]),
    S(16, 15, 0, [("记住：客户姓王，喜欢喝茶。", "记下了。"), ("又一段【挡】内容。", "好。")]),
    S(17, 9, 0, [("昨天的会开得怎么样？", "定价已经定了。")]),
]
Q3 = (datetime(2026, 3, 18, 9, 0), ["客户喜欢喝什么？", "昨天开会讨论了什么"], [["客户", "茶"]], ["memory/daily/2026-03-16.md"])

LONG = "This is a long assistant reply with many details. " * 40
PASTE = "我粘贴了一大段日志：" + "ERROR something failed at line 42; " * 120


def g4():  # 很长的助手回复和用户粘贴，30 段会话：压缩、切批、硬切、索引卡整理和硬上限
    out = []
    for i in range(30):
        d, h = 1 + i // 3, 8 + (i % 3) * 5
        pairs = [(f"记住：第{i}件长期的事，这是一条比较长的设定，用来把索引卡撑大，编号{i}，内容包括习惯、偏好、固定日程、常去的地方和常用的工具等等很多细节。", LONG),
                 (PASTE if i % 5 == 0 else f"今天第{i}段对话，聊了一些琐事。", "好的。" + LONG[:300])]
        out.append((datetime(2026, 4, d, h, 0), [{"role": r, "content": c} for u, a in pairs for r, c in (("user", u), ("assistant", a))]))
    return out


Q4 = (datetime(2026, 4, 12, 9, 0), ["第3件长期的事是什么？"], [["长期的事", "设定"]], ["MEMORY.md"])

G5 = [  # 先说一个事实，后来改口：取代、按需对账
    S(20, 10, 0, [("我的周会在每周一上午十点。", "好的。")]),
    S(21, 10, 0, [("周会改成每周二下午两点了。", "知道了。")]),
    S(22, 10, 0, [("actually the weekly meeting moved to Wednesday.", "Noted.")]),
]
Q5 = (datetime(2026, 3, 23, 9, 0), ["周会是什么时候？"], [["周会", "weekly meeting"]], ["memory/daily/2026-03-21.md"])


def g6():  # 大量用户消息，中英各半：记事本超上限时按条丢、中文估算 0.65、单条超 800 字
    out = []
    for i in range(70):
        lang_en = i % 2 == 0
        pairs = []
        for j in range(6):
            u = (f"Day {i} note {j}: I talked about topic number {i * 10 + j} with plenty of extra words to fill the notebook up quickly. " * 2) if lang_en \
                else (f"第{i}天第{j}条：今天聊了第{i * 10 + j}号话题，说了很多很多的细节，为了把记事本撑满。" * 3)
            if i == 5 and j == 0:
                u = "这是一条超长的消息。" * 120
            pairs.append((u, "OK."))
        out.append((datetime(2026, 5, 1, 8, 0) + timedelta(hours=10 * i), [{"role": r, "content": c} for u, a in pairs for r, c in (("user", u), ("assistant", a))]))
    return out


Q6 = (datetime(2026, 6, 1, 9, 0), ["topic number 5"], [["topic number 5"]], ["MEMORY.md"])


class Golden(unittest.TestCase):
    maxDiff = 4000

    def compare(self, script, q):
        qtime, questions, queries, paths = q
        rc, rf, rr = run_reference(script, qtime, questions, queries, paths)
        ec, ef, er = run_engine(script, qtime, questions, queries, paths)
        self.assertGreater(len(rc), 0)
        self.assertEqual(len(rc), len(ec), f"调用次数：参考 {[c[0] for c in rc]} / 新 {[c[0] for c in ec]}")
        for i, (a, b) in enumerate(zip(rc, ec)):
            self.assertEqual(a[0], b[0], f"第 {i} 次调用的任务")
            self.assertEqual(a[1], b[1], f"第 {i} 次调用的系统提示词（{a[0]}）")
            self.assertEqual(a[2], b[2], f"第 {i} 次调用的材料（{a[0]}）")
        self.assertEqual(sorted(rf), sorted(ef), "文件列表")
        for k in rf:
            self.assertEqual(rf[k].decode("utf-8"), ef[k].decode("utf-8"), k)
        idx = ref_newmem.MAIN_PROMPT.index("# 常驻上下文")
        self.assertEqual(rr["system"], ref_newmem.MAIN_PROMPT[:idx] + er["system"])
        self.assertEqual(rr["notebook"], er["notebook"])
        for qq in questions:
            self.assertEqual(rr["recall:" + qq], er["recall:" + qq], qq)
        self.assertEqual(rr["search"], er["search"])
        self.assertEqual(rr["get"], er["get"])
        return rc, rf

    def test_g1_english(self):
        calls, files = self.compare(G1, Q1)
        self.assertIn("rel", "".join(c[0][:3] for c in calls) + " ".join(c[0] for c in calls))
        self.assertTrue(any(k.startswith("memory/people/") and not k.endswith("INDEX.md") for k in files))

    def test_g2_chinese_secrets(self):
        calls, files = self.compare(G2, Q2)
        blob = b"".join(files.values()).decode("utf-8")
        self.assertNotIn("123456", blob)

    def test_g3_content_filter(self):
        calls, files = self.compare(G3, Q3)
        self.assertIn("（未整理）", files["memory/daily/2026-03-16.md"].decode("utf-8"))

    def test_g4_long(self):
        calls, _ = self.compare(g4(), Q4)
        self.assertIn("tidy", [c[0] for c in calls])

    def test_g5_supersede(self):
        self.compare(G5, Q5)

    def test_g6_notebook_cap(self):
        self.compare(g6(), Q6)


if __name__ == "__main__":
    unittest.main()
