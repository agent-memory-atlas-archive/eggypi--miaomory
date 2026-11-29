"""把评测代码（core/newmem_opt.OptMemory）放到「不常驻」的宿主上：只覆盖宿主相关的几处，记忆规则一条不改。

覆盖了什么、为什么（对应 docs/DESIGN.md）：
- 消息和进度：消息从数据库来（store.Database），进度（kv、line_seen、逻辑时钟、统计）整体存成一行 JSON。
- 记账什么时候到点（4.6.2）：评测里一次喂一整段会话，安静 10 分钟后记账。这里按会话分段：
  一个会话里还没记账、所在轮次已经结束的消息，从第一条往后连着取，下一条在「段尾 + 10 分钟」之后才来就断开；
  段尾 = 最后一条消息和它那一轮结束时间里较晚的那个；到点时间 = 段尾 + 10 分钟。这个会话有一轮还开着、
  并且开始得比到点时间早，就说明对话还在继续，先不到点。只有一个会话时，和评测代码的到点时间完全相同。
- 提前记账（v2 5.2，设计稿，默认开）：一轮结束时这个会话没记的内容已经够一批，不等安静，立刻到点。
- 复盘前先记账（v2 第 8 节，默认开）。
- 两类失败（4.7）：暂时性失败（ModelTransientError）什么都不写、进度不动、稍后重试；内容原因照评测代码的路径。
- 记账按批记进度、「记住」的排队成功后才标记完成（4.7）。
- 关系整理命中超过 6 页时分批，成功后才清队列（v2 5.6、第 8 节）；不超过 6 页时和评测代码逐字节相同。
- 复盘失败不记进度（v2 第 8 节）。
- 每个流程只看到它那个时刻之前的消息（4.6.1）。
- memory_search 附的「紧接着的助手回复」、memory_get 的前后各一条，只在同一个会话里找（3.3 的 D8、D9）。
- memory_get 读不到 workspace/（遗忘存档）、记忆根之外和符号链接逃出去的文件（6.7.3）。
- 理解逐步加深（deepen.py，HostOptions.deepen，默认关）：开着时每晚复盘走 nightly_deep，关着时调评测代码原样的 nightly。
"""
import copy
import math
import os
from miaomory.oscompat import atomic_text
import re
from collections import defaultdict
from datetime import datetime, timedelta
from typing import Dict, List, Optional, Tuple

from .config import HostOptions
from .deepen import UNDERSTANDING, DeepenMixin
from .core import llm
from .core import newmem
from .core.newmem_opt import (PAGE_TYPES, T, OptMemory, cj, eff_len, looks_secret, one_line)
from .model import ModelTransientError
from .store import iso, parse

# 3.2 第 12 条：评测代码里改索引卡的那段（基类 apply_keeping）用的是旧的凭证规则（没有中文口语那几条），
# 条目和流水用的是新规则。统一成新规则：新规则只多拦不少拦，英文 18.8 万条消息上多命中 0 条，不影响已测结果。
from .core import newmem_opt as _opt  # noqa: E402
_base_secret = getattr(newmem.looks_secret, "_base", newmem.looks_secret)


def _unified_secret(t):  # 和 newmem_opt.looks_secret 同一条规则；它内部调 newmem.looks_secret，所以这里留住旧函数，免得自己调自己
    t = t or ""
    return _base_secret(t) or any(p.search(t) for p in _opt.ZH_SECRET) or any(p.search(t) for p in _opt.SECRET_KV) or bool(_opt.CARD_SPACED.search(t))


_unified_secret._base = _base_secret
newmem.looks_secret = _unified_secret

BASE_STATS = {"claims_considered": 0, "claims_rejected": 0, "claims_inserted": 0, "keep_calls": 0,
              "quiet_runs": 0, "hourly_runs": 0, "nightly_runs": 0, "tidy_runs": 0, "errors": []}


def init_files(root: str, tz_label: str = "UTC") -> bool:
    """按评测代码的模板建记忆文件（只建不存在的）。USER.md 的时区初值换成本机时区（3.3 的 A2）。"""
    os.makedirs(root, exist_ok=True)
    made = False
    for rel, text in T.items():
        p = os.path.join(root, rel)
        if os.path.exists(p):
            continue
        if rel == "USER.md" and tz_label and tz_label != "UTC":
            text = text.replace("- **Timezone:** UTC\n", f"- **Timezone:** {tz_label}\n")
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with atomic_text(p) as f:
            f.write(text)
        made = True
    return made


NIGHT_TAGS = ("nightly", "nightly2")  # 复盘这一次有没有成功只看这两个；周整理（weekly）、补建（rebuild）失败不算复盘失败


class HostMemory(DeepenMixin, OptMemory):
    db = None
    host: HostOptions = None
    _deep_detail = None

    def nightly(self, day):
        if self.C("deepen"):
            return self.nightly_deep(day)
        if os.path.exists(self.path(UNDERSTANDING)):  # 开关关过：旧流程接着写整体理解，下次打开时不把它当成手改
            self.kv["deep.stale"] = True
        return super().nightly(day)

    # ================================================================ 打开和保存
    @classmethod
    def open(cls, root, cfg, state, messages, db=None, host=None, turns=None):
        obj = cls.__new__(cls)
        obj.root = root
        st = state or {}
        obj.kv = copy.deepcopy(st.get("kv") or {})
        obj.line_seen = {k: datetime.fromisoformat(v) for k, v in (st.get("line_seen") or {}).items()}
        obj.now = parse(st.get("now"))
        obj.stats = copy.deepcopy(st.get("stats") or BASE_STATS)
        obj.requests = []
        obj._req_seqs = []
        obj.cfg = {**cfg}
        obj._defaults()
        obj.db = db
        obj.host = host or HostOptions()
        obj._all = messages
        obj.messages = list(messages)
        obj._by_id = {m["id"]: m for m in messages}
        obj._turns = turns or {}
        obj._wall = None
        return obj

    def dump_state(self) -> dict:
        errs = self.stats.get("errors") or []
        if len(errs) > 200:
            self.stats["errors"] = errs[-200:]
        return {"kv": self.kv, "line_seen": {k: v.isoformat() for k, v in self.line_seen.items()},
                "now": iso(self.now), "stats": self.stats}

    def _mark(self, ids):
        ids = [i for i in ids if i in self._by_id and not self._by_id[i].get("booked")]
        for i in ids:
            self._by_id[i]["booked"] = True
        if self.db is not None and ids:
            self.db.mark_booked(ids)

    # ================================================================ 记账：按批记进度、「记住」成功后才标记完成
    def book_batch(self, batch):
        reqs, seqs = list(self.requests), list(self._req_seqs)
        try:
            super().book_batch(batch)
        except BaseException:
            self.requests, self._req_seqs = reqs, seqs  # 失败时「记住」的内容留给下一个尝试的批
            raise
        if reqs:
            if self.db is not None:
                self.db.finish_requests(seqs, self.now)
            self._req_seqs = []
        self._mark([m["id"] for m, _ in batch])

    def book_batch_safe(self, batch, depth=0):
        super().book_batch_safe(batch, depth)  # 暂时性失败会穿过去，不标记
        self._mark([m["id"] for m, _ in batch])

    def _book_rows(self, rows):
        pend = self.db.pending_requests() if self.db is not None else []
        self.requests = [r["text"] for r in pend]
        self._req_seqs = [r["seq"] for r in pend]
        try:
            if rows and (self.requests or any(m["role"] == "user" for m in rows)):
                self.book(rows)
            self._mark([m["id"] for m in rows])
        finally:
            self.requests, self._req_seqs = [], []

    # ================================================================ 到点
    def _turn_end(self, m, wall):
        if not m.get("turn_id"):
            return m["ts"]
        t = self._turns.get((m.get("session_id", ""), m["turn_id"]))
        if t is None:
            return m["ts"]
        if t["closed_at"]:
            return t["closed_at"]
        tmo = t["opened_at"] + timedelta(minutes=self.host.turn_open_timeout_min)
        return tmo if tmo <= wall else None

    def _line_len(self, m):
        line = f"[{m['id']}] {m['ts'].strftime('%Y-%m-%d %H:%M')} {m['role']}：{one_line(self.compact(m))}"
        return eff_len(line) if self.C("zh_fix") else len(line)

    def _early(self, seg, wall):
        """提前记账：从段首累计到某一轮结束时已经够一批，到点时间就是那一轮结束的时间。"""
        size = turns = 0
        for i, m in enumerate(seg):
            size += self._line_len(m)
            turns += m["role"] == "user"
            if size >= self.C("book_chars") or turns >= self.C("book_turns"):
                j = i
                while j + 1 < len(seg) and seg[j + 1].get("turn_id") and seg[j + 1].get("turn_id") == m.get("turn_id"):
                    j += 1
                if j + 1 < len(seg) or not m.get("turn_id"):
                    end = max(self._turn_end(x, wall) or x["ts"] for x in seg[:j + 1])
                    return end, seg[:j + 1]
                end = self._turn_end(seg[j], wall)
                return (end, seg[:j + 1]) if end else None
        return None

    def _segments(self, wall, any_quiet=False):
        """每个会话最早的一段没记账的消息：[(到点时间, 会话, 消息列表)]。any_quiet=True 时不管安静，只要轮次结束了就算。"""
        quiet = timedelta(minutes=self.C("quiet_min"))
        by_sid = defaultdict(list)
        for m in self._all:
            if not m.get("booked"):
                by_sid[m.get("session_id", "")].append(m)
        out = []
        for sid, rows in by_sid.items():
            rows.sort(key=lambda x: x["seq"])
            seg, end = [], None
            for m in rows:
                te = self._turn_end(m, wall)
                if te is None:
                    break
                if seg and not any_quiet and m["ts"] >= end + quiet:
                    break
                seg.append(m)
                end = max(x for x in (end, te, m["ts"]) if x is not None)
            if not seg:
                continue
            due = end + quiet
            if not any_quiet:
                for (s, _), t in self._turns.items():
                    if s == sid and not t["closed_at"] and t["opened_at"] + timedelta(minutes=self.host.turn_open_timeout_min) > wall \
                            and t["opened_at"] < due:
                        due = None
                        break
                if self.host.book_early:
                    ea = self._early(seg, wall)
                    if ea and (due is None or ea[0] < due):
                        due, seg = ea
            if due is not None:
                out.append((due, sid, seg))
        return out

    def next_due(self):
        wall = self._wall or self.now or datetime.now()
        cands = [(due, "book:" + sid) for due, sid, _ in self._segments(wall)]
        q = self.kv.get("ent.queue") or []
        if q and self.C("rel_v2"):
            first = datetime.fromisoformat(q[0]["at"])
            cands.append((first.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1), "rel"))
        last = self.kv.get("memory.lastDream")
        days = sorted({m["ts"].strftime("%Y-%m-%d") for m in self._all if m["role"] == "user"})
        for d in days:
            if last and d <= last:
                continue
            t = datetime.fromisoformat(d + "T23:30:00")
            ra = self.kv.get("host.nightRetryAt")
            if ra:
                t = max(t, datetime.fromisoformat(ra))
            cands.append((t, "nightly:" + d))
            break
        if not cands:
            return None
        t, name = min(cands)
        return (max(t, self.now) if self.now else t, name)

    def retry_at(self) -> Optional[datetime]:
        r = self.kv.get("host.retry")
        return datetime.fromisoformat(r["at"]) if r else None

    def run_due(self, until: datetime, on_job=None) -> List[dict]:
        """评测代码 advance 的同一套算法：反复取最早到点的流程，把逻辑时钟拨到它的到点时间再执行。"""
        self._wall = until
        report = []
        ra = self.retry_at()
        if ra and ra > until:
            return report
        guard = 0
        stopped = False
        while guard < 2000:
            guard += 1
            nd = self.next_due()
            if not nd or nd[0] > until:
                break
            self.now = max(self.now, nd[0]) if self.now else nd[0]
            name = nd[1]
            self.messages = [m for m in self._all if m["ts"] <= self.now]  # 只看到点之前的消息
            calls0 = sum(llm.CALLS.values())
            item = {"job": name.split(":")[0], "logical_at": self.now, "status": "ok", "detail": {}}
            try:
                if name.startswith("book:"):
                    item["detail"] = self._job_book(name[5:])
                elif name == "rel":
                    item["detail"] = self._job_rel()
                elif name.startswith("nightly:"):
                    item["detail"] = self._job_nightly(name[8:])
                self.kv.pop("host.retry", None)
            except ModelTransientError as e:
                r = self.kv.get("host.retry") or {}
                n = r.get("n", 0) + 1
                steps = list(self.host.retry_minutes) or [60]
                mins = steps[n - 1] if n <= len(steps) else steps[-1]
                self.kv["host.retry"] = {"at": iso(until + timedelta(minutes=mins)), "n": n, "kind": e.kind}
                item["status"] = "retry_later"
                item["detail"] = {"kind": e.kind}
                stopped = True
            except Exception as e:  # 引擎自己的意外：照评测代码的办法，一分钟后重试一次，再失败就跳过这一批
                self.stats["errors"].append(f"{name}: {e}")
                item["status"] = "error"
                item["detail"] = {"error": str(e)[:200]}
                if name.startswith("book:"):
                    tries = self.kv.get("book.tries", 0) + 1
                    self.kv["book.tries"] = tries
                    if tries > 1:
                        seg = {s: rows for _, s, rows in self._segments(until)}.get(name[5:]) or []
                        self._mark([m["id"] for m in seg])
                        self.kv["book.tries"] = 0
                        item["status"] = "gave_up"
                    else:
                        self.kv["host.retry"] = {"at": iso(until + timedelta(minutes=1)), "n": 0, "kind": "error"}
                        stopped = True
                elif name == "rel":
                    self.kv["ent.queue"] = []
                elif name.startswith("nightly:"):
                    self.kv["memory.lastDream"] = name[8:]
            item["model_calls"] = sum(llm.CALLS.values()) - calls0
            report.append(item)
            if on_job:
                on_job(item)
            if stopped:
                break
        self.messages = list(self._all)
        if not stopped:
            self.now = max(self.now or until, until)
        return report

    # ================================================================ 三个流程
    def _job_book(self, sid):
        seg = {s: rows for _, s, rows in self._segments(self._wall)}.get(sid) or []
        rows = [m for m in seg if m["ts"] <= self.now]
        self._book_rows(rows)
        self.kv["book.tries"] = 0
        return {"session": sid[:12], "messages": len(rows)}

    def _flush_all(self):
        """复盘前先把时间不晚于现在、轮次已经结束的账记完（不等安静）。"""
        n = 0
        for _, sid, seg in sorted(self._segments(self._wall, any_quiet=True), key=lambda x: x[2][0]["seq"]):
            rows = [m for m in seg if m["ts"] <= self.now]
            if rows:
                self._book_rows(rows)
                n += len(rows)
        return n

    def _job_nightly(self, d):
        detail = {"day": d}
        if self.C("flush_before_nightly"):
            detail["flushed"] = self._flush_all()
        snap = copy.deepcopy(self.kv.get("night.pending"))
        before = sum(llm.FAILURES.get(t, 0) for t in NIGHT_TAGS)
        self._deep_detail = None
        try:
            self.nightly(d)
        except ModelTransientError:
            self.kv["night.pending"] = snap
            raise
        if self._deep_detail:
            detail["deep"] = self._deep_detail
        if sum(llm.FAILURES.get(t, 0) for t in NIGHT_TAGS) > before:  # 内容原因失败：不记进度，下次再试；同一天失败满次数就跳过
            if snap is None:
                self.kv.pop("night.pending", None)
            else:
                self.kv["night.pending"] = snap
            fails = self.kv.setdefault("host.nightFail", {})
            fails[d] = fails.get(d, 0) + 1
            if fails[d] >= self.host.nightly_max_tries:
                fails.pop(d, None)
                self.kv["memory.lastDream"] = d
                self.kv.pop("host.nightRetryAt", None)
                detail["skipped"] = True
            else:
                self.kv["host.nightRetryAt"] = iso((self._wall or self.now) + timedelta(minutes=60))
                detail["failed"] = True
            return detail
        self.kv["memory.lastDream"] = d
        self.kv.pop("host.nightRetryAt", None)
        (self.kv.get("host.nightFail") or {}).pop(d, None)
        return detail

    # ---------------------------------------------------------------- 关系整理（v2 5.6 分批）
    @staticmethod
    def _names_of(ents):
        names = set()
        for e in ents:
            names.add(e["name"].lower())
            names.update(a.lower() for a in e.get("aliases", []))
        return names

    @staticmethod
    def _page_hit(p, names):
        return any(n.lower() in names or any(n.lower() in x or x in n.lower() for x in names if len(x) >= 3) for n in p["names"])

    def _upd(self, p):
        return self._field(self.read(p["rel"]), ["Last updated", "最近更新"]) or ""

    def _rel_call(self, q, hit, metas):
        """评测代码 relationships_v2 里拼材料、调模型、写页面的部分，原样。返回是否成功。"""
        pages_txt = "\n\n".join(f"--- {p['rel']} ---\n{self.read(p['rel'])[:self.C('rel_page_chars')]}" for p in hit) or "（没有命中的现有页面）"
        if self.C("rel_recent"):
            hit_rels = {p["rel"] for p in hit}
            others = sorted([p for p in metas if p["rel"] not in hit_rels], key=self._upd, reverse=True)
            listed = hit + others[:self.C("rel_names")]
        else:
            listed = metas[:self.C("rel_names")]
        name_list = "\n".join(f"- {p['rel']}：{', '.join(p['names'])}" for p in listed) or "（还没有任何页面）"
        facts = "\n".join(f"- [{e['type']}] {e['name']}" + (f"（别名：{', '.join(e['aliases'])}）" if e.get("aliases") else "") + f"：{e['fact']}（{e['day']}）" for e in q)
        try:
            res = cj(self.REL2, f"{self.lang_line()}\n\n今天是 {self.day()}。\n\n新事实：\n{facts}\n\n可能相关的现有页面：\n{pages_txt}\n\n现有页面名单（路径：名字和别名）：\n{name_list}", "relationships", self.cfg)
        except ModelTransientError:
            raise
        except Exception as e:
            self.stats["errors"].append(f"relationships: {e}")
            return False
        for pg in (res.get("pages") or []) if isinstance(res, dict) else []:
            if not isinstance(pg, dict):
                continue
            t = pg.get("type") if pg.get("type") in PAGE_TYPES else "people"
            slug = re.sub(r"[\\/:*?\"<>|\s.]+", "-", one_line(pg.get("slug")))[:40].strip("-")
            content = str(pg.get("content") or "").strip()
            if not slug or slug.upper() == "INDEX" or not content.startswith("# ") or looks_secret(content):
                continue
            self.write(f"memory/{t}/{slug}.md", content + "\n")
        return True

    def rel_batches(self, q, metas):
        """[(这一批的实体, 这一批的页面)]。命中不超过 rel_pages 页时只有一批，和评测代码相同。"""
        cap = self.C("rel_pages")
        hit = [p for p in metas if self._page_hit(p, self._names_of(q))]
        if len(hit) <= cap:
            return [(list(q), hit)]
        chunks = [hit[i:i + cap] for i in range(0, len(hit), cap)]
        out = []
        for i, ch in enumerate(chunks):
            ents = [e for e in q if any(self._page_hit(p, self._names_of([e])) for p in ch)]
            if i == 0:
                ents += [e for e in q if not any(self._page_hit(p, self._names_of([e])) for p in hit)]  # 要新建页的放第一批
            out.append(([e for e in q if any(e is x for x in ents)], ch))
        return out

    def _job_rel(self):
        q = list(self.kv.get("ent.queue") or [])
        if not q:
            return {}
        self.stats["rel_runs"] += 1
        metas = self.pages_meta()
        batches = self.rel_batches(q, metas)
        failed = []
        for i, (ents, pages) in enumerate(batches):
            if i > 0:  # 每批开始前按当时的页面重新拼名单：前一批新建的页，后一批就能看到
                metas = self.pages_meta()
                rels = {p["rel"] for p in pages}
                pages = [p for p in metas if p["rel"] in rels]
            try:
                ok = self._rel_call(ents, pages, metas)
            except ModelTransientError:
                keep = []
                for e in [x for b in batches[i:] for x in b[0]] + failed:
                    if not any(e is k for k in keep):
                        keep.append(e)
                self.kv["ent.queue"] = keep
                raise
            if not ok:
                failed += [e for e in ents if not any(e is f for f in failed)]
        keep = []
        for e in failed:  # 失败的那批留在队列，下一个整点再试；同一个实体失败满次数就丢弃
            e = dict(e)
            e["tries"] = e.get("tries", 0) + 1
            if e["tries"] < self.host.rel_max_tries:
                e["at"] = self.now.isoformat()
                keep.append(e)
        self.kv["ent.queue"] = keep
        self.render_indexes()
        return {"entities": len(q), "batches": len(batches), "failed": len(failed)}

    # ================================================================ 读：同一个会话里找前后条；路径安全
    def _neighbors(self, mid):
        m = self._by_id.get(mid)
        if not m:
            return None, None
        same = [x for x in self.messages if x.get("session_id", "") == m.get("session_id", "")]
        idx = next((i for i, x in enumerate(same) if x["id"] == mid), None)
        if idx is None:
            return None, None
        return (same[idx - 1] if idx > 0 else None), (same[idx + 1] if idx + 1 < len(same) else None)

    def search(self, queries, max_results=6, min_score=0.35):
        """评测代码 OptMemory.search 原样，只把「紧接着的那条」改成在同一个会话里找。"""
        out = self._search_wm(queries, max_results, min_score) if self.C("word_match") else newmem.NewMemory.search(self, queries, max_results, min_score)
        if not (self.C("raw_ctx") or self.C("recall_v2")):
            return out
        res = []
        for line in out.split("\n"):
            res.append(line)
            if self.C("raw_ctx"):
                mm = re.match(r"^- Message ID: (m\d+) \| Speaker: (\w+)", line)
                if mm and mm.group(1) in self._by_id:
                    pv, nx = self._neighbors(mm.group(1))
                    if mm.group(2) == "user" and nx is not None and nx["role"] == "assistant":
                        res.append(f"  ↳ 紧接着的助理回复（{nx['id']}，共 {len(nx['text'])} 字，全文用 memory_get 读 conversation/{nx['id']}）：{one_line(nx['text'])[:300]}")
                    elif mm.group(2) == "assistant" and pv is not None and pv["role"] == "user":
                        res.append(f"  ↳ 前一条用户消息（{pv['id']}）：{one_line(pv['text'])[:200]}")
        txt = "\n".join(res)
        if self.C("recall_v2"):
            txt = txt.replace("（同一件事有多条记录时，以日期最新的为准；和每次都带的长期记忆冲突时，以长期记忆为准。）",
                              "（同一件事以日期最新的记录为准；长期记忆里日期更早或没写日期的行，不压过更新的记录。标「整理留底」的是长期索引卡整理时挪出的旧行，可能已被改写。）")
        return txt

    def _safe_rel(self, path) -> Optional[str]:
        raw = str(path or "").strip()
        rel = os.path.normpath(raw.lstrip("~/").lstrip("/"))
        if rel.startswith("..") or os.path.normcase(rel.split(os.sep)[0]) == "workspace":
            return None
        if os.name == "nt" and (os.path.isabs(rel) or ":" in rel):
            return None
        root = os.path.realpath(self.root)
        real = os.path.realpath(os.path.join(root, rel))
        if not (real == root or real.startswith(root + os.sep)):
            return None
        if os.path.normcase(os.path.relpath(real, root).split(os.sep)[0]) == "workspace":
            return None
        return rel

    def get_file(self, path, frm=1, lines=80):
        p = str(path or "")
        m = re.match(r"^/?conversation/(m\d+)$", p.strip())
        if m:
            target = self._by_id.get(m.group(1))
            if target is None or target.get("hidden"):
                return f"找不到消息 {m.group(1)}。"
            saved = self.messages
            self.messages = [x for x in saved if x.get("session_id", "") == target.get("session_id", "")]
            try:
                return super().get_file(path, frm, lines)
            finally:
                self.messages = saved
        if self._safe_rel(p) is None:
            return f"找不到记忆文件 {path}。可读的有 MEMORY.md、USER.md、memory/daily/YYYY-MM-DD.md、memory/people/<名字>.md、memory/projects/<名字>.md 等。"
        return super().get_file(path, frm, lines)
