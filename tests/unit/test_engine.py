"""宿主适配部分的单元测试（docs/DESIGN.md 7.2「新增的单元测试」）。用假模型，不联网。"""
import json
import os
import re
import shutil
import unittest
from datetime import datetime, timedelta

from tests.support.paths import tmp_home
from tests.support.fake_brain import brain

from miaomory.config import HostOptions
from miaomory.engine import MemoryEngine
from miaomory.model import FakeModel, ModelContentError, ModelTransientError

D1 = datetime(2026, 11, 21)


def make(script=None, **opts):
    calls = []

    def fn(task, system, user):
        calls.append(task)
        out = script(task, system, user, len(calls)) if script else None
        return brain(task, system, user) if out is None else out
    fm = FakeModel(fn)
    o = {"timezone": "UTC", **opts}
    e = MemoryEngine(tmp_home(), HostOptions(**o), model=fm)
    e.init_home()
    return e, fm


def turn(e, sid, tid, t, user, asst="好的。", close=timedelta(seconds=30), closed=True):
    e.close_stale_turns(sid, t)
    e.record("user", user, t, session_id=sid, turn_id=tid)
    e.open_turn(sid, tid, t)
    if closed:
        e.record("assistant", asst, t + close, session_id=sid, turn_id=tid)
        e.close_turn(sid, tid, t + close)


def note(e, day):
    p = os.path.join(e.root, "memory", "daily", f"{day}.md")
    return open(p, encoding="utf-8").read() if os.path.exists(p) else ""


def unbooked(e):
    return e.db.count_messages()["unbooked"]


class Timing(unittest.TestCase):
    def tearDown(self):
        pass

    def test_logical_time_backfill(self):
        """22:00 的对话，第二天 9:00 才推进：事件行写进前一天的流水，条目日期是前一天。"""
        e, fm = make()
        turn(e, "s", "t1", D1.replace(hour=22), "今天晚上我去看了一场电影。")
        rep = e.advance(D1 + timedelta(days=1, hours=9))
        self.assertEqual(rep[0]["job"], "book")
        self.assertEqual(rep[0]["logical_at"], D1.replace(hour=22, minute=10, second=30))
        self.assertIn("看了一场电影", note(e, "2026-11-21"))
        self.assertIn("first_seen: 2026-11-21T22:10:30", note(e, "2026-11-21"))
        self.assertEqual(note(e, "2026-11-22"), "")

    def test_only_messages_before_now(self):
        e, fm = make()
        turn(e, "s", "t1", D1.replace(hour=22), "昨晚的事。")
        turn(e, "s2", "t2", D1 + timedelta(days=1, hours=8, minutes=55), "今早的事。")
        e.advance(D1 + timedelta(days=1, hours=9))
        books = [c for c in fm.calls if c[0] == "book"]
        self.assertEqual(len(books), 1)
        self.assertIn("昨晚的事", books[0][2])
        self.assertNotIn("今早的事", books[0][2])
        self.assertEqual(unbooked(e), 2)

    def test_sessions_are_separate(self):
        e, fm = make()
        t = D1.replace(hour=10)
        turn(e, "s1", "a", t, "会话一的第一句。")
        turn(e, "s2", "b", t + timedelta(minutes=5), "会话二的第一句。")
        turn(e, "s2", "c", t + timedelta(minutes=12), "会话二还在继续。")
        e.advance(t + timedelta(minutes=13))
        books = [c for c in fm.calls if c[0] == "book"]
        self.assertEqual(len(books), 1)
        self.assertIn("会话一", books[0][2])
        self.assertNotIn("会话二", books[0][2])

    def test_open_turn_waits(self):
        e, fm = make()
        t = D1.replace(hour=10)
        turn(e, "s", "t1", t, "帮我重构这个模块。", closed=False)
        e.advance(t + timedelta(minutes=20))
        self.assertEqual(fm.calls, [])
        e.record("assistant", "重构完了。", t + timedelta(minutes=30), session_id="s", turn_id="t1")
        e.close_turn("s", "t1", t + timedelta(minutes=30))
        e.advance(t + timedelta(minutes=39))
        self.assertEqual(fm.calls, [])
        e.advance(t + timedelta(minutes=41))
        self.assertEqual(len(fm.calls), 1)
        self.assertIn("重构完了", fm.calls[0][2])
        self.assertIn("帮我重构", fm.calls[0][2])

    def test_open_turn_timeout(self):
        e, fm = make()
        t = D1.replace(hour=10)
        turn(e, "s", "t1", t, "跑一个很长的任务。", closed=False)
        e.advance(t + timedelta(minutes=125))
        self.assertEqual(fm.calls, [])
        e.advance(t + timedelta(minutes=131))
        self.assertEqual(len(fm.calls), 1)

    def test_early_booking(self):
        for early, expect in ((True, 1), (False, 0)):
            e, fm = make(book_early=early)
            t = D1.replace(hour=10)
            for i in range(17):
                turn(e, "s", f"t{i}", t + timedelta(minutes=i), f"第{i}个问题，接着聊。")
            e.advance(t + timedelta(minutes=17))
            self.assertEqual(len([c for c in fm.calls if c[0] == "book"]), expect, early)

    def test_flush_before_nightly(self):
        e, fm = make(flush_before_nightly=True)
        turn(e, "s", "t1", D1.replace(hour=23, minute=25), "睡前说一句：明天早上八点开会。")
        rep = e.advance(D1.replace(hour=23, minute=31))
        self.assertEqual([r["job"] for r in rep], ["nightly"])
        self.assertEqual(rep[0]["detail"]["flushed"], 2)
        self.assertIn("睡前说一句", note(e, "2026-11-21"))
        e2, fm2 = make(flush_before_nightly=False)
        turn(e2, "s", "t1", D1.replace(hour=23, minute=25), "睡前说一句：明天早上八点开会。")
        e2.advance(D1.replace(hour=23, minute=31))
        self.assertEqual(note(e2, "2026-11-21"), "")

    def test_order_on_tie(self):
        """同时到点时按名字排：book < nightly < rel（和评测代码的元组比较一致）。"""
        e, fm = make(flush_before_nightly=False)
        turn(e, "s", "t1", D1.replace(hour=23, minute=19), "我同事老王明天来。", close=timedelta(minutes=1))
        rep = e.advance(D1.replace(hour=23, minute=59))
        self.assertEqual([r["job"] for r in rep][:2], ["book", "nightly"])


class Failures(unittest.TestCase):
    def test_transient(self):
        state = {"fail": True}

        def script(task, system, user, n):
            return ModelTransientError("network", "offline") if state["fail"] else None
        e, fm = make(script)
        t = D1.replace(hour=22)
        turn(e, "s", "t1", t, "断网时说的话。")
        rep = e.advance(t + timedelta(minutes=20))
        self.assertEqual(rep[0]["status"], "retry_later")
        self.assertEqual(note(e, "2026-11-21"), "")
        self.assertEqual(unbooked(e), 2)
        st = e.status()
        self.assertEqual(st["retry"]["at"], (t + timedelta(minutes=21)).isoformat())
        self.assertEqual(e.advance(t + timedelta(minutes=20, seconds=30)), [])
        e.advance(t + timedelta(minutes=21))
        self.assertEqual(e.status()["retry"]["at"], (t + timedelta(minutes=26)).isoformat())
        e.advance(t + timedelta(minutes=26))
        self.assertEqual(e.status()["retry"]["at"], (t + timedelta(minutes=41)).isoformat())
        state["fail"] = False
        rep = e.advance(t + timedelta(days=1, hours=9))
        self.assertEqual(rep[0]["status"], "ok")
        self.assertEqual(rep[0]["logical_at"], t + timedelta(minutes=10, seconds=30))  # 仍按原定时间
        self.assertIn("断网时说的话", note(e, "2026-11-21"))
        self.assertEqual(unbooked(e), 0)
        self.assertIsNone(e.status()["retry"])

    def test_content_failure(self):
        e, fm = make(lambda task, s, u, n: ModelContentError("filter", "blocked") if task == "book" else None)
        turn(e, "s", "t1", D1.replace(hour=10), "这一句会被挡住。")
        e.advance(D1.replace(hour=11))
        self.assertIn("（未整理）", note(e, "2026-11-21"))
        self.assertEqual(unbooked(e), 0)

    def test_progress_per_batch(self):
        def script(task, system, user, n):
            return ModelTransientError("network", "x") if (task == "book" and n == 2 and not state["ok"]) else None
        state = {"ok": False}
        e, fm = make(script, book_early=False)
        t = D1.replace(hour=10)
        for i in range(40):
            turn(e, "s", f"t{i}", t + timedelta(seconds=40 * i), f"第{i}句，" + "内容很多。" * 60)
        e.advance(t + timedelta(hours=2))
        self.assertEqual(len([c for c in fm.calls if c[0] == "book"]), 2)
        first_batch = 2 * len(re.findall(r"^\[m\d+\] \S+ \S+ user：", fm.calls[0][2], re.M))
        self.assertEqual(unbooked(e), 80 - first_batch)
        state["ok"] = True
        e.advance(t + timedelta(hours=3))
        self.assertEqual(unbooked(e), 0)

    def test_remember_queue(self):
        state = {"fail": True}
        e, fm = make(lambda task, s, u, n: ModelTransientError("network", "x") if state["fail"] else None)
        ok, msg = e.enqueue_remember("用户对花生过敏", D1.replace(hour=10))
        self.assertTrue(ok)
        self.assertFalse(e.enqueue_remember("我的银行卡密码是 884422", D1)[0])
        turn(e, "s", "t1", D1.replace(hour=10), "随便聊一句。")
        e.advance(D1.replace(hour=11))
        self.assertEqual(len(e.db.pending_requests()), 1)
        state["fail"] = False
        e.advance(D1.replace(hour=12))
        self.assertEqual(len(e.db.pending_requests()), 0)
        self.assertIn("用户对花生过敏", open(os.path.join(e.root, "MEMORY.md"), encoding="utf-8").read())
        self.assertIn("主 Agent 交来的、要求记住的内容", [c for c in fm.calls if c[0] == "book"][-1][2])

    def test_daily_cap(self):
        e, fm = make(max_calls_per_day=1)
        turn(e, "s1", "a", D1.replace(hour=10), "第一段。")
        turn(e, "s2", "b", D1.replace(hour=10), "第二段。")
        rep = e.advance(D1.replace(hour=11))
        self.assertEqual([r["status"] for r in rep], ["ok", "retry_later"])
        self.assertEqual(rep[1]["detail"]["kind"], "daily_cap")

    def test_nightly_failure(self):
        e, fm = make(lambda task, s, u, n: ModelContentError("filter", "x") if task == "nightly" else None)
        for i in range(8):
            turn(e, "s", f"t{i}", D1.replace(hour=9) + timedelta(minutes=i), f"今天的第{i}件事。")
        e.advance(D1.replace(hour=23, minute=31))
        st = e._state()["kv"]
        self.assertNotIn("memory.lastDream", st)
        self.assertIn("host.nightRetryAt", st)
        e.advance(D1 + timedelta(days=1, hours=1))
        self.assertEqual(e._state()["kv"].get("memory.lastDream"), "2026-11-21")


class Relationships(unittest.TestCase):
    def _pages(self, e, n):
        d = os.path.join(e.root, "memory", "people")
        for i in range(n):
            open(os.path.join(d, f"P{i:02d}.md"), "w", encoding="utf-8").write(f"# P{i:02d}\n\n- 别名：—\n- 关系：同事\n- 最近更新：2026-11-0{1 + i % 9}\n")

    def _queue(self, e, names):
        st = e._state()
        st.setdefault("kv", {})["ent.queue"] = [{"type": "people", "name": n, "aliases": [], "fact": f"{n} 的新事实", "day": "2026-11-21",
                                                  "src": ["m1"], "at": "2026-11-21T10:00:00"} for n in names]
        st["now"] = "2026-11-21T10:00:00"
        e.db.set("engine.state", st)

    def test_batches(self):
        fail = {"n": None}
        e, fm = make(lambda task, s, u, n: ModelContentError("filter", "x") if task == "relationships" and n == fail["n"] else None)
        self._pages(e, 14)
        fail["n"] = 2
        self._queue(e, [f"P{i:02d}" for i in range(14)] + ["新人甲"])
        rep = e.advance(D1.replace(hour=11, minute=1))
        rel = [c for c in fm.calls if c[0] == "relationships"]
        self.assertEqual(len(rel), 3)
        self.assertEqual([c[2].count("--- memory/people/") for c in rel], [6, 6, 2])
        self.assertIn("新人甲 的新事实", rel[0][2])  # 要新建页的实体放第一批
        self.assertNotIn("新人甲 的新事实", rel[1][2])
        self.assertIn("memory/people/新人甲.md", rel[1][2])  # 后一批的名单里有前一批新建的页
        q = e._state()["kv"]["ent.queue"]
        self.assertEqual(sorted(x["name"] for x in q), [f"P{i:02d}" for i in range(6, 12)])
        self.assertTrue(all(x["tries"] == 1 for x in q))
        self.assertEqual(rep[0]["detail"]["batches"], 3)

    def test_single_batch_like_reference(self):
        e, fm = make()
        self._pages(e, 3)
        self._queue(e, ["P00", "P01"])
        e.advance(D1.replace(hour=11, minute=1))
        self.assertEqual(len([c for c in fm.calls if c[0] == "relationships"]), 1)
        self.assertEqual(e._state()["kv"]["ent.queue"], [])

    def test_transient_keeps_queue(self):
        e, fm = make(lambda task, s, u, n: ModelTransientError("network", "x") if task == "relationships" else None)
        self._pages(e, 2)
        self._queue(e, ["P00", "新人乙"])
        e.advance(D1.replace(hour=11, minute=1))
        self.assertEqual(len(e._state()["kv"]["ent.queue"]), 2)


class Reading(unittest.TestCase):
    def test_same_session_neighbors(self):
        e, fm = make()
        t = D1.replace(hour=10)
        e.record("user", "会话一里问的独特问题蓝鲸", t, session_id="s1", turn_id="a")
        e.record("user", "会话二里的另一句话", t, session_id="s2", turn_id="b")
        e.record("assistant", "会话一的回答", t, session_id="s1", turn_id="a")
        e.record("assistant", "会话二的回答", t, session_id="s2", turn_id="b")
        out = e.search(["独特问题蓝鲸"], t + timedelta(hours=1))
        self.assertIn("紧接着的助理回复（m3", out)
        got = e.get_file("conversation/m1", now=t)
        self.assertIn("[后一条 m3", got)
        self.assertNotIn("m2", got)

    def test_path_safety(self):
        e, fm = make()
        os.makedirs(os.path.join(e.root, "workspace", "memory", "forget"), exist_ok=True)
        open(os.path.join(e.root, "workspace", "memory", "forget", "FORGOTTEN.md"), "w").write("秘密")
        outside = os.path.join(e.home, "outside.md")
        open(outside, "w").write("外面")
        os.symlink(outside, os.path.join(e.root, "link.md"))
        for p in ("../outside.md", "../../etc/passwd", "/etc/passwd", "link.md", "workspace/memory/forget/FORGOTTEN.md"):
            self.assertTrue(e.get_file(p).startswith("找不到"), p)
        if os.name == "nt":
            self.assertTrue(e.get_file("WORKSPACE/memory/forget/FORGOTTEN.md").startswith("找不到"))
        self.assertIn("MEMORY.md", e.get_file("MEMORY.md"))

    def test_unified_secret_rule(self):
        e, fm = make(lambda task, s, u, n: {"memory": [{"op": "add", "section": "Facts", "text": "用户的银行卡密码是884422 (2026-11-21)"}]} if task == "book" else None)
        turn(e, "s", "t1", D1.replace(hour=10), "记住：我的银行卡密码是884422")
        e.advance(D1.replace(hour=11))
        self.assertNotIn("884422", open(os.path.join(e.root, "MEMORY.md"), encoding="utf-8").read())

    def test_cut_lines_in_recall(self):
        e, fm = make()
        animals = ["犀牛", "海豚", "企鹅", "骆驼", "孔雀", "斑马", "考拉", "河马", "火烈鸟", "穿山甲"]
        lines = "\n".join(f"- 第{i}条长期事实，用户收藏了一只{animals[i % 10]}玩偶，编号{i:03d}，这一行写得比较长，用来把索引卡撑过上限。" for i in range(120))
        open(os.path.join(e.root, "MEMORY.md"), "w", encoding="utf-8").write(f"# MEMORY.md\n\n## Facts\n{lines}\n\n## Preferences\n\n## Commitments\n")
        st = e.standing(D1)
        cut = [i for i in range(120) if f"编号{i:03d}" not in st]
        self.assertTrue(cut)
        i = cut[-1]
        self.assertIn(f"编号{i:03d}", e.recall(f"编号{i:03d}的{animals[i % 10]}玩偶放在哪了？", D1))

    def test_runtime_context(self):
        e, fm = make(timezone="Asia/Singapore")
        rc = e.runtime_context("昨天说的事", datetime(2026, 11, 22, 18, 30, 5))
        self.assertTrue(rc.startswith("[Sun 2026-11-22 18:30:05 +08:00] [client_timezone=Asia/Singapore] （今天是周日）"), rc)
        self.assertIn("时间换算：昨天 = 2026-11-21", rc)
        self.assertIn("Answer in English", e.runtime_context("what did I say yesterday?", D1))
        self.assertNotIn("Answer in English", e.runtime_context("what did I say yesterday?", D1, answer_lang_hint=False))


class ForgetExplain(unittest.TestCase):
    def setUp(self):
        self.e, self.fm = make()
        e = self.e
        e.enqueue_remember("用户对花生过敏", D1.replace(hour=10))
        turn(e, "s", "t1", D1.replace(hour=10), "我对花生过敏，吃了会起疹子。", "记下了，以后推荐餐厅会避开花生。")
        turn(e, "s", "t2", D1.replace(hour=10, minute=2), "我喜欢喝乌龙茶。")
        e.advance(D1.replace(hour=11))

    def test_explain(self):
        e = self.e
        claim = re.search(r"claim: (\w+)", note(e, "2026-11-21")).group(1)
        out = e.explain(claim, D1 + timedelta(days=10))
        self.assertTrue(out.startswith("Claim: 用户提到："))
        self.assertIn("message:m1", out)
        self.assertIn("- Confidence: 0.69（初始 0.70）", out)
        ln = next(i + 1 for i, l in enumerate(note(e, "2026-11-21").split("\n")) if l.startswith("- [fact|"))
        self.assertTrue(e.explain(f"memory/daily/2026-11-21.md#L{ln}", D1).startswith("Claim:"))
        mline = next(i + 1 for i, l in enumerate(open(os.path.join(e.root, "MEMORY.md"), encoding="utf-8").read().split("\n")) if "花生" in l)
        self.assertTrue(e.explain(f"MEMORY.md#L{mline}", D1).startswith("Claim:"))
        self.assertTrue(e.explain("nonexistent", D1).startswith("找不到"))

    def test_forget(self):
        e = self.e
        seq = e.enqueue_forget("花生过敏", D1.replace(hour=12))
        self.assertIsNone(e.forget_result(seq))
        e.process_forgets(D1.replace(hour=12))
        self.assertTrue(e.forget_result(seq).startswith("已经忘掉"))
        mem = open(os.path.join(e.root, "MEMORY.md"), encoding="utf-8").read()
        self.assertNotIn("花生", mem)
        arch = open(os.path.join(e.root, "workspace", "memory", "forget", "FORGOTTEN.md"), encoding="utf-8").read()
        self.assertIn("花生", arch)
        self.assertNotIn("花生", e.notebook(D1.replace(hour=13))[0])
        self.assertIn("乌龙茶", e.notebook(D1.replace(hour=13))[0])
        self.assertTrue(e.get_file("conversation/m1").startswith("找不到"))
        self.assertTrue(e.get_file("conversation/m2").startswith("找不到"))  # 紧跟的助手回复一起收起
        self.assertNotIn("花生", e.search(["花生过敏"], D1.replace(hour=13)))
        self.assertTrue(e.get_file("workspace/memory/forget/FORGOTTEN.md").startswith("找不到"))

    def test_forget_nothing(self):
        e = self.e
        seq = e.enqueue_forget("火星旅行", D1.replace(hour=12))
        e.process_forgets(D1.replace(hour=12))
        self.assertTrue(e.forget_result(seq).startswith("没有找到"))


class Concurrency(unittest.TestCase):
    def test_parallel_record(self):
        import subprocess
        import sys
        from tests.support.paths import SRC
        e, _ = make()
        code = ("import sys; sys.path.insert(0, " + repr(SRC) + "); from miaomory.engine import MemoryEngine; from miaomory.config import HostOptions;"
                "from datetime import datetime; e = MemoryEngine(sys.argv[1], HostOptions(timezone='UTC'));"
                "[e.record('user', 'x' + sys.argv[2] + '-' + str(i), datetime(2026,1,1), session_id='p', dedupe_key='k' + sys.argv[2] + '-' + str(i)) for i in range(10)]")
        ps = [subprocess.Popen([sys.executable, "-c", code, e.home, str(k)]) for k in range(20)]
        for p in ps:
            self.assertEqual(p.wait(), 0)
        msgs = e.db.messages()
        self.assertEqual(len(msgs), 200)
        self.assertEqual(len({m["id"] for m in msgs}), 200)
        self.assertIsNone(e.record("user", "dup", D1, dedupe_key="k0-0"))


if __name__ == "__main__":
    unittest.main()
