import json
"""newmem_opt.py 几条代码路径的单元测试：不调模型，几秒跑完。

用法：python3 tests_opt.py
覆盖：句末截断、字段类型修正、相对时间换算、用户长消息压缩、每批硬上限、记账失败的拆批和兜底、
MEMORY.md 硬上限、修复线程上限、教训上限、事件行去编号、英文词边界匹配、过期条目保留、小日子并入复盘。
"""
import shutil
import tempfile
from datetime import datetime, timedelta

import newmem_opt as no
from newmem_opt import OptMemory, as_list, cut_sentence, parse_reltime

R3 = {"json_mode": True, "fix_fields": True, "book_split": True, "strip_marks": True, "syn_caps": True, "ctx_sentence": True,
      "answer_lang": True, "tail_events": True, "caps9": True, "repair_cap": True, "rel_recent": True, "night_merge": True,
      "stop_v2": True, "num_rule": True, "keep_expired": True, "word_match": True, "strip_ids": True, "lessons_cap": 12,
      "night_merge2": True, "where_free": True, "kw_example2": True}
NOW = datetime(2023, 6, 21, 10, 0)  # 周三
FAILED = []


def check(name, cond, detail=""):
    print(("✓ " if cond else "✗ ") + name + ("" if cond else f"  —— {detail}"))
    if not cond:
        FAILED.append(name)


def fresh(cfg=R3):
    d = tempfile.mkdtemp(prefix="opt_t_")
    m = OptMemory(d, cfg)
    m.now = NOW
    return m, d


def t_pure():
    s = "第一句很长很长很长。第二句也很长很长。第三句"
    check("句末截断停在句号", cut_sentence(s, 18) == "第一句很长很长很长。第二句也很长很长。"[:18].rsplit("。", 1)[0] + "。", cut_sentence(s, 18))
    check("不超长时原样", cut_sentence("短句", 10) == "短句")
    check("字段：字符串包成一条", as_list("以后先确认再发") == ["以后先确认再发"])
    check("字段：字典取 text", as_list([{"text": "a"}, "b", ["c"]]) == ["a", "b", "c"])
    check("字段：空值", as_list(None) == [] and as_list("  ") == [])
    rt = {x[0]: (x[1], x[2]) for x in parse_reltime("What did I fix last weekend, and yesterday?", NOW)}
    check("相对时间：昨天", rt.get("昨天") == (NOW.date() - timedelta(1),) * 2, rt)
    check("相对时间：上个周末", rt.get("上个周末") == (datetime(2023, 6, 17).date(), datetime(2023, 6, 18).date()), rt)
    rt2 = parse_reltime("I bought it 3 days ago", NOW)
    check("相对时间：3 天前", rt2 and rt2[0][1] <= NOW.date() - timedelta(3) <= rt2[0][2], rt2)


def t_compact_and_batches():
    m, d = fresh()
    long_user = "开头" + "字" * 5000 + "结尾"
    out = m.compact({"id": "m1", "role": "user", "text": long_user})
    check("用户长消息：保留首尾、注明原文编号", out.startswith("开头") and out.endswith("结尾") and "m1" in out and len(out) < 2200, len(out))
    for i in range(30):
        m.record("user", f"第 {i} 段" + "内容" * 400, NOW + timedelta(minutes=i))
    bs = m.book_batches(m.messages)
    sizes = [sum(len(l) for _, l in b) for b in bs]
    check("每批不超过 9000 字", max(sizes) <= m.C("batch_hard"), sizes)
    check("没有丢消息", sum(len(b) for b in bs) == 30)
    shutil.rmtree(d)


def t_book_fallback():
    m, d = fresh()
    for i in range(4):
        m.record("user", f"我今天买了第 {i} 双鞋", NOW + timedelta(minutes=i))
        m.record("assistant", "好的", NOW + timedelta(minutes=i, seconds=30))
    calls = []

    def boom(batch):
        calls.append(len(batch))
        raise RuntimeError("HTTP 400 content filter")

    m.book_batch = boom
    m.book_batch_safe([(x, "") for x in m.messages])
    note = m.read(m.note_rel(m.day()))
    check("记账失败：对半拆开重试", len(calls) >= 3, calls)
    check("记账失败：每条用户消息都写了兜底流水", all(f"第 {i} 双鞋" in note for i in range(4)), note)
    check("记账失败：记了失败类型", m.stats.get("book_fail_kind", {}).get("filter", 0) >= 1, m.stats)
    shutil.rmtree(d)


def t_caps():
    m, d = fresh()
    rows = [f"- 第 {i} 行事实" + "很长" * 40 + f" (2023-05-{i % 28 + 1:02d})" for i in range(40)]
    m.write("MEMORY.md", "# MEMORY\n\n## Facts\n" + "\n".join(rows) + "\n")
    keep = rows[0][2:].strip()
    m.hard_cap_memory(protected_texts={keep})
    mem = m.read("MEMORY.md")
    check("MEMORY.md 硬上限：降到 2600 字以内", len(mem) <= 2600, len(mem))
    check("MEMORY.md 硬上限：受保护的行留着", keep in mem)
    check("MEMORY.md 硬上限：挪走的写进留底", "索引卡整理留底" in m.read(m.note_rel(m.day())))

    p = "dreams/alignment/REPAIR_THREADS.yaml"
    old = (NOW - timedelta(days=20)).isoformat()
    new = (NOW - timedelta(days=1)).isoformat()
    th = [f"- {{id: r{i}, opened_at: '{old if i < 2 else new}', trigger: x}}" for i in range(8)]
    m.write(p, "# repair threads\n" + "\n".join(th) + "\n")
    m.prune_repairs()
    left = [l for l in m.read(p).split("\n") if l.startswith("- ")]
    check("修复线程：最多 5 条", len(left) <= 5, len(left))
    check("修复线程：超过 14 天的关掉", not any("r0" in l or "r1," in l for l in left), left)

    txt = m.read("AGENTS.md")
    m.write("AGENTS.md", no.newmem.set_section(txt, "Lessons", "\n".join(f"- 教训 {i}：以后要先确认再执行" for i in range(20))))
    m.cap_lessons(12)
    ls = no.newmem.list_of(m.read("AGENTS.md"), "Lessons")
    check("教训：最多 12 条、留最新的", len(ls) == 12 and ls[-1].startswith("教训 19") and ls[0].startswith("教训 8"), ls[:2])
    check("教训：挪走的写进留底", "教训整理留底" in m.read(m.note_rel(m.day())))
    shutil.rmtree(d)


def t_strip_ids():
    m, d = fresh()
    mid = m.record("user", "我把旧运动鞋放进鞋架了", NOW)
    res = {"note": {"title": "鞋", "lines": [{"t": "10:00 用户把旧运动鞋放进鞋架（m1, m2）", "src": [mid]}]}}
    m.apply_book(res, {mid: m.messages[0]}, {}, m.read("MEMORY.md"), False)
    note = m.read(m.note_rel(m.day()))
    check("事件行：编号只出现一次（由代码按来源补）", "（m1, m2）" not in note and note.count("m1") == 1, note)
    shutil.rmtree(d)


def t_word_match():
    m, _ = fresh()
    check("词边界：life 不命中 wildlife", not m.has("i love wildlife photos", "life"))
    check("词边界：shoe 命中 shoes", m.has("my old shoes", "shoe"))
    check("词边界：box 命中 boxes", m.has("two boxes", "box"))
    check("中文仍按子串", m.has("旧运动鞋放进鞋架", "鞋架"))
    m2, _ = fresh({**R3, "word_match": False})
    check("开关关闭时照旧按子串", m2.has("i love wildlife", "life"))


def t_keep_expired():
    m, d = fresh()
    m.now = datetime(2023, 6, 1, 9, 0)
    mid = m.record("user", "这周末我要把旧运动鞋放进鞋架", m.now)
    m.append_verified([{"kind": "event", "salience": "medium", "text": "用户打算周末把旧运动鞋放进鞋架", "quote": "这周末我要把旧运动鞋放进鞋架",
                        "sources": [mid], "keywords": ["sneakers", "shoe rack"], "valid_until": "2023-06-04"}], "t1")
    m.now = NOW
    cl = [c for c in m.all_claims()]
    check("过期判定：条目状态为 expired", cl and cl[0]["status"] == "expired", cl and cl[0].get("status"))
    items, _, _ = m.corpus()
    exp = [x for x in items if x.get("expired")]
    check("过期条目：留在检索语料里并标注", exp and exp[0]["text"].startswith("（一次性安排，已于 2023-06-04 到期）"), exp)
    rc = m.recall("Where did I put my old sneakers?")
    check("过期条目：自动检索能带出", "鞋架" in rc, rc[:300])
    m2 = OptMemory.load_state(d, {**R3, "keep_expired": False}) if False else None
    shutil.rmtree(d)


def t_night_merge2():
    m, d = fresh()
    calls = []
    orig = no.cj
    no.cj = lambda *a, **k: calls.append(a[2]) or {}
    try:
        day0 = datetime(2023, 6, 1, 20, 0)
        for k in range(3):  # 三天，每天 2 轮用户发言
            dd = day0 + timedelta(days=k)
            for j in range(2):
                m.record("user", f"第 {k} 天第 {j} 句", dd + timedelta(minutes=j))
            m.now = dd + timedelta(hours=3)
            m.nightly(dd.strftime("%Y-%m-%d"))
        check("小日子：前两天并入、第三天满 3 天就复盘", calls.count("nightly") == 1 and m.kv.get("night.pending") == [], (calls, m.kv.get("night.pending")))
        calls.clear()
        dd = day0 + timedelta(days=5)
        for j in range(4):
            m.record("user", f"第 5 天第 {j} 句", dd + timedelta(minutes=j))
        m.nightly(dd.strftime("%Y-%m-%d"))
        dd2 = day0 + timedelta(days=6)
        for j in range(4):
            m.record("user", f"第 6 天第 {j} 句", dd2 + timedelta(minutes=j))
        m.nightly(dd2.strftime("%Y-%m-%d"))
        check("小日子：累计超过 6 轮就复盘", calls.count("nightly") == 1 and m.kv.get("night.pending") == [], (calls, m.kv.get("night.pending")))
    finally:
        no.cj = orig
    shutil.rmtree(d)


def t_kw_example():
    m, _ = fresh()
    check("关键词示例：换成和考题无关的", "充电宝" not in m.book_system() and "用户养了一只猫" in m.book_system())


R4 = {**R3, "quote_ch": True, "recall_trim": True, "book_strict": True, "syn_fix": True}


def t_book_strict():
    m, d = fresh(R4)
    mid = m.record("user", "I go to yoga three times a week now", NOW)
    bad = {"note": {"title": "x", "lines": [{"t": "10:00 用户说现在每周三次瑜伽", "src": [mid]}, "t2", "src2"]}}
    try:
        m.apply_book(bad, {mid: m.messages[0]}, {}, m.read("MEMORY.md"), False)
        raised = False
    except ValueError as e:
        raised = "JSON" in str(e)
    check("结构校验：流水行不是对象时按 JSON 错误抛出", raised)
    check("结构校验：抛出前什么都没写", "瑜伽" not in m.read(m.note_rel(m.day())))
    check("结构校验：计数", m.stats.get("book_struct_err") == 1)
    ok = {"note": {"title": "x", "lines": [{"t": "10:00 用户说现在每周三次瑜伽", "src": [mid]}]}}
    m.apply_book(ok, {mid: m.messages[0]}, {}, m.read("MEMORY.md"), False)
    check("结构校验：正常输出照常写入", "瑜伽" in m.read(m.note_rel(m.day())))
    m2, d2 = fresh(R3)
    mid2 = m2.record("user", "x", NOW)
    try:
        m2.apply_book(bad, {mid2: m2.messages[0]}, {}, m2.read("MEMORY.md"), False)
        check("开关关闭时不校验（照旧写入）", True)
    except Exception:
        check("开关关闭时不校验（照旧写入）", False)
    shutil.rmtree(d); shutil.rmtree(d2)


def t_quote_channel():
    m, d = fresh(R4)
    m.now = datetime(2023, 11, 30, 9, 0)
    m.record("user", "Work has been crazy. To cope with anxiety I started going to yoga classes, which is three times a week, and journaling.", m.now)
    m.record("assistant", "That sounds like a healthy routine.", m.now)
    m.now = datetime(2023, 8, 1, 9, 0)
    mid0 = m.record("user", "I do yoga twice a week to help with my anxiety.", m.now)
    m.append_verified([{"kind": "fact", "salience": "medium", "text": "The user attends yoga classes twice a week to help with anxiety.",
                        "quote": "I do yoga twice a week", "sources": [mid0], "keywords": ["yoga", "anxiety"]}], "t")
    m.now = datetime(2023, 12, 5, 9, 0)
    rc = m.recall("How often do I attend yoga classes to help with my anxiety?")
    check("原话通道：没成条目的新原话也能带出", "three times a week" in rc, rc)
    check("原话通道：标注用户原话和编号", "用户原话" in rc and "m1" in rc, rc)
    check("原话通道：已被入选条目引用的消息不重复带", rc.count("I do yoga twice a week") == 0, rc)
    m3 = OptMemory.load_state(d, {**R4, "quote_ch": False}) if False else None
    shutil.rmtree(d)


def t_recall_trim():
    m, d = fresh(R4)
    day0 = datetime(2023, 5, 1, 9, 0)
    for k in range(40):
        m.now = day0 + timedelta(days=k)
        mid = m.record("user", f"I planted tomato seedlings batch {k} " + "and watered the garden " * 8, m.now)
        m.append_note("garden", [f"09:00 User planted tomato seedlings batch {k} and talked about the garden at length " + "lorem " * 25 + f"（{mid}）"])
    m.now = day0 + timedelta(days=41)
    rc = m.recall("What did I plant in the garden two weeks ago? tomato seedlings")
    body = rc.split("\n（同一件事")[0]
    check("按行取舍：不超过 1800 字", len(body) <= 1800, len(body))
    check("按行取舍：不在半行处截断", not body.endswith("…") or body.endswith("（截断）") or body.split("\n")[-1].startswith("- "), body[-80:])
    lines = body.split("\n")
    tr = [i for i, l in enumerate(lines) if "该时间段内的记录" in l]
    check("按行取舍：时间段记录排在前面", tr and tr[0] == 0, lines[:2])
    shutil.rmtree(d)


def t_syn_fix():
    m, d = fresh(R4)
    m.now = datetime(2023, 6, 1, 23, 0)
    for j in range(8):
        m.record("user", f"今天第 {j} 句", datetime(2023, 6, 1, 20, j))
    orig = no.cj
    no.cj = lambda *a, **k: {"dream": "今天用户主要在问记账。", "synthesis": {"where": "细节去 memory/daily 查", "who": "一段没有依据的字符串"}}
    try:
        m.nightly("2023-06-01")
    finally:
        no.cj = orig
    syn = m.read("dreams/alignment/ALIGNMENT_SYNTHESIS.md")
    check("整体理解：字符串小节兜成对象（细节去哪找免依据，写入）", "细节去 memory/daily 查" in syn, syn[-300:])
    check("整体理解：没有依据的其他小节仍被拦下", "一段没有依据的字符串" not in syn)
    shutil.rmtree(d)


R5 = {**R4, "qa_rules": False, "stop_v2": False, "asst_quote": True, "sup_events": True}


def t_asst_quote():
    m, d = fresh(R5)
    m.now = datetime(2023, 5, 20, 9, 0)
    m.record("user", "Can you write a short comedy script about my coworker Andy at the office party?", m.now)
    m.record("assistant", "Sure! INT. OFFICE - NIGHT. Andy walks in wearing an untidy, stained white shirt, holding a plate of cake.", m.now)
    m.record("user", "Ha, Andy at the office party is perfect, thanks for the script.", m.now)
    m.now = datetime(2023, 6, 1, 9, 0)
    rc = m.recall("In the script you wrote about Andy at the office party, what was Andy wearing?")
    check("助手原话：答案只在助手回复里也能带出", "stained white shirt" in rc, rc)
    check("助手原话：标注助手原话和编号", "助手原话" in rc and "m2" in rc, rc)
    check("助手原话：不占用户原话的名额", "用户原话" in rc, rc)
    m.cfg = {**R5, "asst_quote": False}
    rc2 = m.recall("In the script you wrote about Andy at the office party, what was Andy wearing?")
    check("助手原话：开关关闭时不带", "助手原话" not in rc2, rc2)
    shutil.rmtree(d)


def t_sup_events():
    m, d = fresh(R5)
    m.now = datetime(2023, 6, 20, 9, 0)
    a = m.record("user", "I attended my colleague Alex's graduation from the leadership program.", m.now)
    m.append_verified([{"kind": "event", "salience": "low", "text": "The user attended colleague Alex's graduation from a leadership program.",
                        "quote": "I attended my colleague Alex's graduation", "sources": [a], "keywords": ["graduation", "ceremony"]}], "t1")
    alex = [c for c in m.all_claims()][0]["id"]
    b = m.record("user", "I attended my best friend Rachel's master's graduation.", m.now)
    m.append_verified([{"kind": "event", "salience": "low", "text": "The user attended best friend Rachel's master's graduation.",
                        "quote": "I attended my best friend Rachel's master's graduation", "sources": [b], "keywords": ["graduation", "ceremony"],
                        "supersedes": alex}], "t2")
    f = m.record("user", "I now live in Denver.", m.now)
    m.append_verified([{"kind": "fact", "salience": "medium", "text": "The user lives in Boston.", "quote": "I attended my colleague Alex's graduation",
                        "sources": [a], "keywords": ["live", "city"]}], "t3")
    boston = [c for c in m.all_claims() if "Boston" in c["text"]][0]["id"]
    m.append_verified([{"kind": "fact", "salience": "medium", "text": "The user lives in Denver.", "quote": "I now live in Denver",
                        "sources": [f], "keywords": ["live", "city"], "supersedes": boston}], "t4")
    st = {c["text"]: c["status"] for c in m.all_claims()}
    check("被取代判定：Alex 那条状态为 superseded", any(v == "superseded" and "Alex" in k for k, v in st.items()), st)
    items, _, _ = m.corpus(for_recall=True)
    sup = [x for x in items if x.get("superseded")]
    check("被取代的事件条目：留在检索语料里并标注", len(sup) == 1 and "Alex" in sup[0]["text"] and sup[0]["text"].startswith("（后来有更新的记录）"), sup)
    check("被取代的事实条目：照旧排除", not any("Boston" in x["text"] for x in items), [x["text"] for x in items])
    m.now = datetime(2023, 7, 1, 9, 0)
    rc = m.recall("How many graduation ceremonies have I attended?")
    check("被取代的事件条目：自动检索能带出", "Alex" in rc and "Rachel" in rc, rc)
    m.cfg = {**R5, "sup_events": False}
    check("被取代的事件条目：开关关闭时照旧排除（原话通道仍可能带出原话）", not any(x.get("superseded") for x in m.corpus(for_recall=True)[0])
          and "后来有更新的记录" not in m.recall("How many graduation ceremonies have I attended?"))
    shutil.rmtree(d)


def t_asst_low():
    day0 = datetime(2023, 5, 1, 9, 0)
    q = "What did I plant in the garden two weeks ago with the kelp fertilizer?"

    def build(cfg, n_days, kelp_days):
        m, d = fresh(cfg)
        for k in range(n_days):
            m.now = day0 + timedelta(days=k)
            kelp = " and added kelp fertilizer" if k in kelp_days else ""
            mid = m.record("user", f"I planted tomato seedlings batch {k}{kelp} " + "and watered the garden " * 8, m.now)
            uniq = " ".join(f"w{k}x{j}" for j in range(30))  # 每行用词不同，避免被当成重复行合并
            m.append_note("garden", [f"09:00 User planted tomato seedlings batch {k}{kelp} in the garden {uniq}（{mid}）"])
        m.record("assistant", "Kelp fertilizer is great for tomato seedlings; dilute the kelp fertilizer before watering the garden.", m.now)
        m.now = day0 + timedelta(days=n_days + 1)
        return m, d
    m, d = build({**R5, "asst_low": True}, 40, {20, 24, 26, 28, 30, 33, 35})
    body = m.recall(q).split("\n（同一件事")[0]
    m.cfg = {**R5, "asst_low": False}
    body_off = m.recall(q).split("\n（同一件事")[0]
    check("助手原话只用剩余空间：超限时助手行最先丢掉", body and "助手原话" not in body and len(body) <= 1800, body[-300:])
    n_on = sum(1 for l in body.split("\n") if "助手原话" not in l)
    n_off = sum(1 for l in body_off.split("\n") if "助手原话" not in l)
    check("助手原话只用剩余空间：其他证据行不少于不开时", n_on >= n_off, (n_on, n_off))
    m2, d2 = build({**R5, "asst_low": True}, 3, {1})
    rc2 = m2.recall(q)
    check("助手原话只用剩余空间：没超限时照常带", "助手原话" in rc2, rc2)
    shutil.rmtree(d); shutil.rmtree(d2)


R4F = {**R4, "qa_rules": False, "stop_v2": False}  # 第 4 轮定稿 r4-final


def t_notebook():
    m, d = fresh({**R4F, "notebook": True})
    day0 = datetime(2023, 5, 1, 9, 0)
    m.now = day0
    a = m.record("user", "I bought $500 boots from a designer store.", m.now)
    m.append_note("shopping", [f"09:00 User bought designer boots for $500（{a}）"])
    m.append_verified([{"kind": "event", "salience": "low", "text": "The user bought designer boots for $500.", "quote": "I bought $500 boots",
                        "sources": [a], "keywords": ["boots", "shopping"]}], "t1")
    old = [c for c in m.all_claims()][0]["id"]
    m.now = day0 + timedelta(days=2)
    b = m.record("user", "Actually the boots were $450 after the discount.", m.now)
    m.append_verified([{"kind": "fact", "salience": "low", "text": "The boots cost $450 after discount.", "quote": "the boots were $450",
                        "sources": [b], "keywords": ["boots", "price"], "supersedes": old}], "t2")
    nb, dropped = m.notebook()
    check("记事本：带流水事件行", "designer boots for $500" in nb and "  - " in nb, nb)
    check("记事本：带条目正文，被取代的标旧说法", "（旧说法，已被更新）：The user bought designer boots" in nb and "· 条目：The boots cost $450" in nb, nb)
    check("记事本：按天排列并带星期", nb.index("2023-05-01（周一）") < nb.index("2023-05-03（周三）") and dropped == 0, nb[:200])
    m.now = day0 + timedelta(days=3)
    m.cfg = {**R4F}
    rc_off = m.recall("How much did I spend on luxury items?")
    m.cfg = {**R4F, "notebook": True}
    rc_on = m.recall("How much did I spend on luxury items?")
    check("记事本：不改变自动检索块", rc_off == rc_on, (rc_off, rc_on))
    shutil.rmtree(d)
    m, d = fresh({**R4F, "notebook": True, "notebook_cap": 300})
    for k in range(20):
        m.now = day0 + timedelta(days=k)
        mid = m.record("user", f"Day {k} note", m.now)
        m.append_note("diary", [f"09:00 User wrote diary entry number {k} about the weather and errands（{mid}）"])
    nb, dropped = m.notebook()
    check("记事本：超上限时先丢最早的日子", dropped > 0 and "entry number 19" in nb and "entry number 0 " not in nb and m.est_tokens(nb) <= 340, (dropped, nb[:120]))
    check("记事本：注明有几天没带上", nb.startswith(f"（更早的 {dropped} 天"), nb[:60])
    shutil.rmtree(d)


def t_qa_flags():
    import llm as L
    seen = []
    orig = L.chat

    def fake(msgs, **kw):
        seen.append((msgs, kw))
        return {"content": "ok"}
    L.chat = fake
    try:
        for cfg in (R4F, {**R4F, "qa_think": True, "qa_temp0": True, "notebook": True}):
            m, d = fresh(cfg)
            m.now = datetime(2023, 5, 1, 9, 0)
            a = m.record("user", "I visited the science museum today.", m.now)
            m.append_note("trips", [f"09:00 User visited the science museum（{a}）"])
            no.answer(m, "How many museums did I visit?", datetime(2023, 5, 5, 9, 0))
            shutil.rmtree(d)
    finally:
        L.chat = orig
    (m0, k0), (m1, k1) = seen[0], seen[1]
    check("开关全关：不开思考、温度 0.2、上限 1500、没有记事本",
          k0.get("thinking") is False and k0.get("temperature") == 0.2 and k0.get("max_tokens") == 1500 and "记事本" not in m0[1]["content"], k0)
    check("开思考、温度 0：参数传到模型调用，输出上限 6000",
          k1.get("thinking") is True and k1.get("temperature") == 0 and k1.get("max_tokens") == 6000, k1)
    check("记事本：放进运行时上下文", "记事本（全部记忆记录" in m1[1]["content"] and "science museum" in m1[1]["content"].split("记事本（")[1], m1[1]["content"][-300:])


def t_nb_variants():
    day0 = datetime(2023, 5, 1, 9, 0)
    m, d = fresh({**R4F, "notebook": True, "nb_dedupe": True})
    m.now = day0
    a = m.record("user", "I bought boots at Nordstrom for $500.", m.now)
    m.append_note("shopping", [f"09:00 User bought boots at Nordstrom for $500（{a}）"])
    m.append_verified([{"kind": "event", "salience": "low", "text": "The user bought boots at Nordstrom for $500.", "quote": "I bought boots at Nordstrom",
                        "sources": [a], "keywords": ["boots"]}], "t1")
    b = m.record("user", "My sister Emma lives in Portland.", m.now)
    m.append_note("family", [f"09:05 User mentioned their sister（{b}）"])
    m.append_verified([{"kind": "fact", "salience": "medium", "text": "The user's sister Emma lives in Portland.", "quote": "My sister Emma lives in Portland",
                        "sources": [b], "keywords": ["sister"]}], "t2")
    nb, _ = m.notebook()
    check("按内容去重：流水已有全部细节的条目不带", "· 条目：The user bought boots" not in nb and "Nordstrom for $500" in nb, nb)
    check("按内容去重：条目有流水没有的专名就留下", "· 条目：The user's sister Emma lives in Portland" in nb, nb)
    m.cfg = {**R4F, "notebook": True}
    nb0, _ = m.notebook()
    check("按内容去重：开关关闭时条目照旧都带", "· 条目：The user bought boots" in nb0, nb0)
    m.cfg = {**R4F, "notebook": True, "nb_user": True}
    nbu, _ = m.notebook()
    check("用户原话版记事本：按天列出用户原话和编号", "2023-05-01（周一）" in nbu and f"I bought boots at Nordstrom for $500.（{a}）" in nbu and "· 条目" not in nbu, nbu)
    shutil.rmtree(d)
    import llm as L
    orig = L.chat
    seen = []
    replies = [{"content": "", "tool_calls": [{"id": "x1", "function": {"name": "memory_search", "arguments": '{"queries": ["boots"]}'}}]},
               {"content": "", "tool_calls": [{"id": "x2", "function": {"name": "memory_search", "arguments": '{"queries": ["shoes"]}'}}]},
               {"content": "done"}]

    def fake(msgs, **kw):
        seen.append([dict(x) for x in msgs])
        return replies[len(seen) - 1]
    L.chat = fake
    try:
        m, d = fresh({**R4F, "notebook": True, "nb_dedupe": True, "nb_ondemand": True})
        m.now = day0
        a = m.record("user", "I bought boots at Nordstrom for $500.", m.now)
        m.append_note("shopping", [f"09:00 User bought boots at Nordstrom for $500（{a}）"])
        ans, tr = no.answer(m, "How much did I spend on shoes?", day0 + timedelta(days=3))
        shutil.rmtree(d)
    finally:
        L.chat = orig
    first_user = seen[0][1]["content"]
    tools = [x["content"] for x in seen[2] if x.get("role") == "tool"]
    check("按需带：一开始不带记事本", "记事本（" not in first_user, first_user[-200:])
    check("按需带：第一次查询的结果里附上记事本，只附一次", len(tools) == 2 and "记事本（" in tools[0] and "记事本（" not in tools[1] and tr.get("nb_sent"), [x[:80] for x in tools])


def t_hybrid_nightly():
    day0 = datetime(2023, 5, 1, 9, 0)
    m, d = fresh({**R4F, "notebook": True, "nb_dedupe": True, "nb_hybrid": True})
    m.now = day0
    a = m.record("user", "I bought boots at Nordstrom for $500.", m.now)
    m.append_note("shopping", [f"09:00 User bought boots at Nordstrom for $500（{a}）"])
    b = m.record("user", "We stayed at the Hilton in Maui for 10 days.", m.now)
    m.append_note("trip", [f"09:05 User talked about a vacation（{b}）"])
    nb, _ = m.notebook()
    check("补漏版：流水没记全数字或专名的用户消息附原话", f"原话：We stayed at the Hilton in Maui for 10 days.（{b}）" in nb, nb)
    check("补漏版：流水已记全的不附", f"原话：I bought boots" not in nb, nb)
    m.write("USER.md", "# USER.md\n\n- **Name:** Sam\n\n## Context\nThe user is a nurse who loves hiking.\n")
    m.write("dreams/alignment/ALIGNMENT_SYNTHESIS.md", "# ALIGNMENT_SYNTHESIS.md\n\n## Who this user is\nA careful planner.\n")
    s_on = m.standing()
    m.cfg = {**m.cfg, "no_nightly_ctx": True}
    s_off = m.standing()
    check("去掉复盘产出：整体理解和用户背景都不带", "careful planner" in s_on and "nurse" in s_on and "careful planner" not in s_off and "nurse" not in s_off, s_off[-400:])
    check("去掉复盘产出：USER.md 其余内容照旧", "**Name:** Sam" in s_off and "INJECTED FILE: USER.md" in s_off, s_off[:400])
    shutil.rmtree(d)


def t_r7():
    day0 = datetime(2023, 5, 1, 9, 0)
    m, d = fresh({**R4F, "notebook": True, "nb_dedupe": True, "nb_hybrid": True, "nb_user_side": True})
    m.now = day0
    a = m.record("user", "Can you suggest bathroom paint colors?", m.now)
    b = m.record("assistant", "Soft whites, pastel hues, light grays.", m.now)
    m.append_note("home", [f"08:14 User asked for bathroom paint colors after replacing the light fixture; assistant suggested soft whites, pastel hues and light grays（{a}, {b}）",
                           f"08:20 Assistant gave a long list of cleaning tips（{b}）"])
    nb, _ = m.notebook()
    check("用户侧：流水只留用户那一半，编号保留", f"User asked for bathroom paint colors after replacing the light fixture（{a}, {b}）" in nb and "soft whites" not in nb, nb)
    check("用户侧：整行都是助手的流水不带", "cleaning tips" not in nb, nb)
    m.cfg = {**m.cfg, "nb_user_side": False}
    check("用户侧：开关关闭时整行照旧", "soft whites" in m.notebook()[0])
    shutil.rmtree(d)
    import llm as L
    orig = L.chat
    seen = []
    def fake_empty(msgs, **kw):
        seen.append(kw)
        return {"content": "", "_finish": "length"} if kw.get("thinking") else {"content": "fallback answer"}
    L.chat = fake_empty
    try:
        m, d = fresh({**R4F, "qa_think": True, "qa_temp0": True, "qa_fallback": True})
        m.now = day0
        ans, tr = no.answer(m, "How many trips did I take?", day0 + timedelta(days=2))
        shutil.rmtree(d)
    finally:
        L.chat = orig
    check("兜底：思考用满上限回答为空时，不开思考重答一次", ans == "fallback answer" and tr.get("fallback") == 1 and seen[-1].get("thinking") is False, (ans, tr.get("fallback"), seen))
    seen2 = []
    def fake_loop(msgs, **kw):
        seen2.append([dict(x) for x in msgs])
        if kw.get("tools"):
            return {"content": "", "tool_calls": [{"id": f"x{len(seen2)}", "function": {"name": "memory_search", "arguments": '{"queries": ["trip"]}'}}]}
        return {"content": "final"}
    L.chat = fake_loop
    try:
        m, d = fresh({**R4F, "qa_fallback": True})
        m.now = day0
        ans, tr = no.answer(m, "How many trips did I take?", day0 + timedelta(days=2))
        shutil.rmtree(d)
    finally:
        L.chat = orig
    check("兜底：查满轮数时最后一轮要求直接给结论", ans == "final" and "不要再查" in seen2[-1][-1]["content"], seen2[-1][-1])


def t_zh():
    ZHC = {**R4F, "zh_fix": True}
    m, d = fresh(ZHC)
    g = m.grams("我的iPhone15续航怎么样")
    check("中文切词：中英混写里英文词完整保留", "iphone15" in g and "续航" in g, g)
    check("中文切词：英文碎片不会出现", not any(x in g for x in ("ip", "ph", "on")), g)
    g2 = m.grams("我上次说的那家餐厅叫什么")
    check("中文切词：含虚字的两字词不参与", "餐厅" in g2 and "说的" not in g2 and "什么" not in g2 and "我上" not in g2, g2)
    check("中文切词：开关关闭时照旧", OptMemory(tempfile.mkdtemp(prefix="opt_t_"), R4F).grams("hello world") == m.grams("hello world"))
    check("中文切词：纯英文不受影响", m.grams("I bought a new phone yesterday") == no.newmem.NewMemory.grams("I bought a new phone yesterday") - no.EXTRA_STOP if R4F.get("stop_v2") else m.grams("I bought a new phone yesterday") == no.newmem.NewMemory.grams("I bought a new phone yesterday"))
    a, b = m.dd_toks("用户在上海买了一台新的笔记本电脑"), m.dd_toks("用户在上海买了一台新笔记本电脑")
    check("中文去重：几乎相同的两句重合度高", len(a & b) >= 0.6 * len(a), (len(a & b), len(a)))
    check("中文去重：英文照旧按词", m.dd_toks("I like tea") == {"i", "like", "tea"})
    check("密钥：卡号紧贴汉字也能认出", no.looks_secret("我的卡号6222021234567890123请记一下"))
    check("密钥：18 位身份证号（末位 X）", no.looks_secret("身份证11010519491231002X"))
    check("密钥：sk- 紧贴汉字", no.looks_secret("密钥sk-abcdefghijklmnop1234在这"))
    check("密钥：普通数字不误判", not no.looks_secret("我花了1200元买了2台"))
    check("字数上限：中文按词元折算", no.eff_len("中" * 100) == 420 and no.eff_len("a" * 100) == 100)
    check("字数上限：少量中文不折算", no.eff_len("hello world 你好") == len("hello world 你好"))
    long_cn = {"id": "m9", "role": "assistant", "text": "\n".join("第%d条建议：多喝水，早点睡觉，每天散步三十分钟，保持心情愉快。" % i for i in range(60))}
    long_en = {"id": "m8", "role": "assistant", "text": "\n".join("Tip %d: drink water, sleep early, walk thirty minutes a day." % i for i in range(60))}
    check("助手骨架：中文按词元折算后更短", len(m.compact(long_cn)) < len(OptMemory(tempfile.mkdtemp(prefix="opt_t_"), R4F).compact(long_cn)), len(m.compact(long_cn)))
    check("助手骨架：英文不变", m.compact(long_en) == OptMemory(tempfile.mkdtemp(prefix="opt_t_"), R4F).compact(long_en))
    check("写入语言：中文对话不要求写英文", m.lang_line("我今天去了上海，见了老同学") == "")
    check("写入语言：英文对话照旧", m.lang_line("I went to Shanghai today") == no.LANG_LINE)
    m.now = datetime(2023, 6, 1, 9, 0)
    mid = m.record("user", "我下周要跟tom去杭州出差", m.now)
    m.write("memory/people/tom.md", "# Tom\n\n- 同事\n")
    m.write("memory/people/INDEX.md", "# 人物\n\n- tom.md：Tom\n")
    rc = m.recall("我跟tom去哪出差")
    check("人名页面：英文名紧贴汉字也能匹配", "memory/people/tom.md" in rc, rc)
    shutil.rmtree(d)
    now = datetime(2023, 6, 21, 10, 0)
    def rt(q):
        return {x[0]: (str(x[1]), str(x[2])) for x in parse_reltime(q, now)}
    check("相对时间：大前天不是前天", rt("大前天买的").get("大前天") == ("2023-06-18", "2023-06-18") and "前天" not in rt("大前天买的"), rt("大前天买的"))
    check("相对时间：上上周不是上周", rt("上上周去哪了").get("上上周") == ("2023-06-05", "2023-06-11") and "上周" not in rt("上上周去哪了"), rt("上上周去哪了"))
    check("相对时间：十二天前不是二天前", "十二天前" in rt("十二天前") and rt("十二天前")["十二天前"][0] == "2023-06-08", rt("十二天前"))
    check("相对时间：两个星期前", "两个星期前" in rt("两个星期前见过他"), rt("两个星期前见过他"))
    check("相对时间：上礼拜等于上周", rt("上礼拜").get("上周") == ("2023-06-12", "2023-06-18"), rt("上礼拜"))
    check("相对时间：上礼拜三", rt("上礼拜三").get("上礼拜三") == ("2023-06-14", "2023-06-14"), rt("上礼拜三"))
    check("相对时间：半个月前", "半个月前" in rt("半个月前"), rt("半个月前"))
    check("相对时间：最近三周是一段区间", rt("最近三周").get("最近三周") == ("2023-05-31", "2023-06-20"), rt("最近三周"))
    check("相对时间：过去两个月", "过去两个月" in rt("过去两个月花了多少"), rt("过去两个月花了多少"))
    check("相对时间：二十三天前", rt("二十三天前").get("二十三天前", ("",))[0] == "2023-05-28", rt("二十三天前"))
    check("相对时间：英文照旧", rt("What did I do 3 days ago?") and "3 days ago" in rt("What did I do 3 days ago?"), rt("What did I do 3 days ago?"))
    # 复盘前先记完
    m, d = fresh({**R4F, "flush_before_nightly": True, "quiet_min": 60})
    calls = []
    m.on_book_due = lambda: calls.append(m.now) or m.kv.update({"book.dueAt": None})
    m.nightly = lambda day: calls.append(("nightly", day))
    m.now = datetime(2023, 6, 1, 23, 0)
    m.ingest_session([{"role": "user", "content": "今晚说个偏好：以后别给我推荐咖啡"}, {"role": "assistant", "content": "好的"}], m.now)
    m.advance(datetime(2023, 6, 2, 9, 0))
    check("复盘前先记完：安静 60 分钟还没到时，复盘前先记账", calls and calls[0] != ("nightly", "2023-06-01") and ("nightly", "2023-06-01") in calls, calls)
    shutil.rmtree(d)


def t_filter_fallback():
    import llm as L
    orig = L.chat
    seen = []
    def fake(msgs, **kw):
        seen.append(msgs[1]["content"])
        if "记事本（" in msgs[1]["content"]:
            raise RuntimeError('HTTP 400: {"error":{"code":"1301","message":"敏感内容"}}')
        return {"content": "answer without notebook"}
    L.chat = fake
    try:
        m, d = fresh({**R4F, "notebook": True, "nb_user": True, "nb_filter_fallback": True})
        m.now = datetime(2023, 5, 1, 9, 0)
        m.record("user", "Some sensitive text here.", m.now)
        ans, tr = no.answer(m, "What did I say?", datetime(2023, 5, 3, 9, 0))
        check("内容过滤兜底：被拒时去掉记事本重答一次", ans == "answer without notebook" and tr.get("filter_fallback") == 1 and m.C("notebook") is True, (ans, tr))
        m.cfg = {**m.cfg, "nb_filter_fallback": False}
        try:
            no.answer(m, "What did I say?", datetime(2023, 5, 3, 9, 0)); raised = False
        except RuntimeError:
            raised = True
        check("内容过滤兜底：开关关闭时照旧报错", raised)
        shutil.rmtree(d)
    finally:
        L.chat = orig

def t_r9():
    import llm as L
    # 遮密钥：只遮命中的那一串
    t = "我的卡号6222021234567890123，密码是abc12345，记一下 sk-abcdefghijklmnop1234 谢谢"
    mt = no.mask_secrets(t)
    check("遮密钥：卡号、密码值、密钥都遮住，其余文字保留", "6222021234567890123" not in mt and "abc12345" not in mt and "sk-abcdefghijklmnop1234" not in mt
          and "我的卡号" in mt and "密码是" in mt and "谢谢" in mt and mt.count(no.SECRET_MASK) == 3, mt)
    check("遮密钥：普通英文不变", no.mask_secrets("I ran 5 miles on 2023-05-01 with Tom.") == "I ran 5 miles on 2023-05-01 with Tom.")
    base = {**R4F, "notebook": True, "nb_user": True}
    m, d = fresh(base)
    for day in range(1, 6):
        for h in range(3):
            m.record("user", f"Day {day} message {h} about item number {day * 10 + h}. " + "x" * 120, datetime(2023, 5, day, 9 + h, 0))
            m.record("assistant", "ok", datetime(2023, 5, day, 9 + h, 1))
    m.record("user", "my token: abcdEFGH1234 please keep", datetime(2023, 5, 5, 20, 0))
    nb0, _ = m.notebook_user()
    m.cfg = {**base, "nb_mask": True}; nb1, _ = m.notebook_user()
    check("记事本遮密钥：只差被遮的那串", nb0 != nb1 and nb1.replace(no.SECRET_MASK, "abcdEFGH1234") == nb0.replace("token: abcdEFGH1234", "token: " + "abcdEFGH1234"), (nb0[-200:], nb1[-200:]))
    # 按条截断：没超上限时逐字相同
    m.cfg = {**base, "nb_trim_msg": True}; nb2, dr2 = m.notebook_user()
    check("按条截断：没超上限时和整天丢逐字相同", nb2 == nb0 and dr2 == 0)
    # 超上限：从最早一条丢起，不整天丢空
    full_tok = m.est_tokens(nb0)
    cap = full_tok // 3
    m.cfg = {**base, "nb_trim_msg": True, "notebook_cap": cap}; nb3, dr3 = m.notebook_user()
    body3 = nb3.split("\n", 1)[1] if dr3 else nb3
    check("按条截断：超上限后不超过上限、最新一条还在、丢的是最早的", m.est_tokens(body3) <= cap and "my token" in nb3 and "Day 1 message 0" not in nb3 and dr3 > 0
          and nb3.startswith(f"（更早的 {dr3} 条"), (dr3, nb3[:120]))
    m.cfg = {**base, "notebook_cap": cap}; nb4, dr4 = m.notebook_user()
    check("按条截断：比整天丢留下的条数多或相同", nb3.count("（m") >= nb4.count("（m"), (nb3.count("（m"), nb4.count("（m")))
    # 单天就超上限：整天丢会丢空，按条丢仍保留最近几条
    m.cfg = {**base, "notebook_cap": 60}; nb5, _ = m.notebook_user()
    m.cfg = {**base, "nb_trim_msg": True, "notebook_cap": 60}; nb6, _ = m.notebook_user()
    check("按条截断：单天超上限时整天丢为空、按条丢仍有内容", "（m" not in nb5 and "（m" in nb6, (nb5[:80], nb6[:200]))
    # 标注、放在前面
    orig = L.chat; seen = []
    def fake(msgs, **kw):
        seen.append(msgs); return {"content": "fine"}
    L.chat = fake
    try:
        m.cfg = {**base, "nb_label": True, "nb_front": True}
        ans, tr = no.answer(m, "What did I say?", datetime(2023, 5, 6, 9, 0))
        sysm, usr = seen[-1][0]["content"], seen[-1][1]["content"]
        check("放在前面：记事本在系统提示词里、不在运行时信息里，且带历史标注", "记事本（" in sysm and "记事本（" not in usr and no.NB_LABEL in sysm
              and sysm.index(no.NB_LABEL) < sysm.index("记事本（") and tr["notebook"].get("front"), (usr[:200],))
        m.cfg = {**base, "nb_label": True}
        no.answer(m, "What did I say?", datetime(2023, 5, 6, 9, 0))
        usr = seen[-1][1]["content"]
        check("只开标注：标注紧挨在记事本前面，在运行时信息里", no.NB_LABEL + "\n记事本（" in usr and "记事本（" not in seen[-1][0]["content"])
        m.cfg = base
        no.answer(m, "What did I say?", datetime(2023, 5, 6, 9, 0))
        check("开关全关：没有标注，记事本仍在运行时信息里", no.NB_LABEL not in seen[-1][1]["content"] and "记事本（" in seen[-1][1]["content"])
    finally:
        L.chat = orig
    shutil.rmtree(d)

def t_r10_secret():
    import llm as L
    pos = ["我的银行卡号6222021234567890123记一下", "卡号是 6222 0212 3456 7890 123", "身份证号11010519900307123X", "密码是Abc@12345",
           "支付密码 123456", "邮箱密码qwer!234", "验证码384920", "my password is hunter22", "card 4111 1111 1111 1111", "PIN码 8842"]
    neg = ["我的手机号13812345678", "订单号 20231103", "密码学这门课挺难", "我忘了密码怎么办", "the password is required for login",
           "PIN code reset", "2006 2008 2010 2012 2014", "花了 1,299 元"]
    check("密钥规则：真实写法全部命中", all(no.looks_secret(t) for t in pos), [t for t in pos if not no.looks_secret(t)])
    check("密钥规则：手机号、订单号、年份、普通说法不误伤", not any(no.looks_secret(t) for t in neg), [t for t in neg if no.looks_secret(t)])
    check("遮密钥：关键词留着，只遮值", no.mask_secrets("支付密码 123456，别忘了") == "支付密码 [已遮蔽]，别忘了" and "8842" not in no.mask_secrets("PIN码 8842"))
    base = {**R4F, "notebook": True, "nb_user": True, "nb_mask": True}
    m, d = fresh(base)
    m.record("user", "Travel plan for May. My card is 4111 1111 1111 1111 and the hotel is Hilton.", datetime(2023, 5, 1, 9, 0))
    m.record("assistant", "Got it, Hilton for May.", datetime(2023, 5, 1, 9, 1))
    orig = L.chat; seen = []
    def fake(msgs, **kw):
        seen.append(msgs)
        if len(seen) == 1:
            return {"content": "", "tool_calls": [{"id": "t1", "function": {"name": "memory_get", "arguments": json.dumps({"path": "conversation/m1"})}}]}
        return {"content": "ok"}
    L.chat = fake
    try:
        m.cfg = {**base, "mask_read": True}
        no.answer(m, "Which hotel and card did I mention for the May travel plan?", datetime(2023, 5, 3, 9, 0))
        allt = json.dumps(seen[-1], ensure_ascii=False)
        check("读取路径遮密钥：自动检索、读对话原文的结果里都看不到卡号", "4111 1111 1111 1111" not in allt and "Hilton" in allt, allt[:300])
        seen.clear(); m.cfg = {**base, "mask_read": False}
        no.answer(m, "Which hotel and card did I mention for the May travel plan?", datetime(2023, 5, 3, 9, 0))
        allt = json.dumps(seen[-1], ensure_ascii=False)
        check("读取路径遮密钥：开关关闭时读原文照旧带原样", "4111 1111 1111 1111" in allt)
    finally:
        L.chat = orig
    shutil.rmtree(d)

def t_r10_drop_one():
    import llm as L
    base = {**R4F, "book_split": True, "book_drop_one": True}
    m, d = fresh(base)
    m.now = datetime(2023, 5, 1, 14, 0)
    m.append_note("未整理", ["14:00（未整理）用户：一段被挡的新闻（m1）"])
    m.append_note("装修", [{"t": "14:05 用户问了地板的事", "src": ["m2"]}] if False else ["14:05 用户问了地板的事（m2）"])
    tail = m.flow_tail()
    check("被挡只剔一条：未整理行不再喂给后面的写入", "未整理" not in tail and "地板" in tail, tail)
    m.cfg = {**base, "book_drop_one": False}
    check("被挡只剔一条：开关关闭时照旧", "未整理" in m.flow_tail() or "被挡" in m.flow_tail())
    m.cfg = base
    calls = []
    orig = L.chat_json
    def fake(system, user, **kw):
        calls.append(user)
        if "assistant" in user.split("新消息")[-1]:
            raise RuntimeError('HTTP 400: {"error":{"code":"1301"}}')
        return {"note": {"title": "装修", "lines": [{"t": "14:10 用户说地板选了橡木", "src": ["m3"]}]}, "claims": []}
    L.chat_json = fake
    try:
        u = {"id": "m3", "role": "user", "text": "地板最后选了橡木", "ts": datetime(2023, 5, 1, 14, 10)}
        a = {"id": "m4", "role": "assistant", "text": "好的", "ts": datetime(2023, 5, 1, 14, 11)}
        m.book_batch_safe([(u, "[m3] 14:10 user：地板最后选了橡木"), (a, "[m4] 14:11 assistant：好的")])
        txt = m.read(m.note_rel(m.day()))
        check("被挡只剔一条：单轮被挡时去掉助手回复重试成功，不写未整理", "橡木" in txt and txt.count("（未整理）") == 1 and m.stats.get("book_drop_asst") == 1, (txt[-300:], m.stats.get("book_drop_asst")))
    finally:
        L.chat_json = orig
    shutil.rmtree(d)

def t_r11_digest():
    base = {**R4F, "notebook": True, "nb_user": True, "nb_trim_msg": True, "nb_digest": True}
    m, d = fresh(base)
    for day in range(1, 6):
        m.now = datetime(2023, 5, day, 20, 0)
        m.append_note(f"第{day}天的话题", [f"20:00 用户聊了第{day}天的事（m{day}）"])
        for h in range(3):
            m.record("user", f"第{day}天第{h}句，说了一些比较长的话，用来把记事本撑满，" + "很长" * 40, datetime(2023, 5, day, 9 + h, 0))
    full, _ = m.notebook_user()
    check("标题目录：没超上限时不出现", "更早日子的目录" not in full)
    m.cfg = {**base, "notebook_cap": m.est_tokens(full) // 3}
    nb, dr = m.notebook_user()
    check("标题目录：超上限时列出被丢掉那几天的小节标题", dr > 0 and "更早日子的目录" in nb and "第1天的话题" in nb and "2023-05-01" in nb, nb[:300])
    m.cfg = {**base, "notebook_cap": m.est_tokens(full) // 3, "nb_digest": False}
    nb2, _ = m.notebook_user()
    check("标题目录：开关关闭时不出现", "更早日子的目录" not in nb2)
    m.cfg = {**base, "notebook_cap": m.est_tokens(full) // 3, "nb_digest_cap": 15}
    nb3, _ = m.notebook_user()
    check("标题目录：超出自己的上限时从最早一天丢起", "第1天的话题" not in nb3, nb3[:200])
    shutil.rmtree(d)

if __name__ == "__main__":
    for f in [t_pure, t_compact_and_batches, t_book_fallback, t_caps, t_strip_ids, t_word_match, t_keep_expired, t_night_merge2, t_kw_example,
              t_book_strict, t_quote_channel, t_recall_trim, t_syn_fix, t_asst_quote, t_sup_events, t_asst_low, t_notebook, t_qa_flags, t_nb_variants, t_hybrid_nightly, t_r7, t_zh, t_filter_fallback, t_r9, t_r10_secret, t_r10_drop_one, t_r11_digest]:
        try:
            f()
        except Exception as e:
            import traceback
            traceback.print_exc()
            FAILED.append(f"{f.__name__} 异常：{e}")
    print(f"\n{'全部通过' if not FAILED else '失败 ' + str(len(FAILED)) + ' 项：' + '、'.join(FAILED)}")
