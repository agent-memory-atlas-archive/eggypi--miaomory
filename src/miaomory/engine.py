"""MemoryEngine：宿主唯一需要用到的类（docs/DESIGN.md 6.1）。

- 收：record、open_turn、close_turn、close_stale_turns、enqueue_remember、enqueue_forget。毫秒级，不调模型。
- 读：session_context、runtime_context、standing、notebook、recall、search、get_file、explain、understanding。不调模型，不改状态。
- 后台：advance、process_forgets、next_due、has_pending_work。只有后台进程调，会调模型。

读取用墙上时间；后台流程用逻辑时间（每个流程在它该执行的那一刻执行，晚了也按原定时间补做）。
"""
import json
import math
import os
from miaomory.oscompat import atomic_text
import re
import time
from datetime import datetime, timedelta
from typing import Callable, List, Optional, Tuple

from . import NAME
from .config import HostOptions, engine_flags
from .core import llm, newmem
from .core.newmem_opt import (NB_LABEL, WEEK_CN, fmt_range, looks_secret, mask_secrets, one_line, parse_reltime)
from .deepen import UNDERSTANDING, counts as deep_counts, parse_list
from .host_memory import HostMemory, init_files
from .model import ModelContentError, ModelTransientError
from .store import Database, iso, parse

STATE_KEY = "engine.state"
THREE_SECTIONS = newmem.MAIN_PROMPT[newmem.MAIN_PROMPT.index("# 常驻上下文"):]   # v2 附录 B.6：主 Agent 提示词里的三段
NB_TITLE = "记事本（用户说过的全部原话，按天按时间排列，括号里是消息编号）："
LANG_HINT = "\n回答语言：用户用英文提问，请用英文回答（Answer in English）。"

# v1 附录 A.6（原型项目 retrieval.mjs 的 FORGET_SYSTEM），原样
FORGET_SYSTEM = """用户要求助理忘掉一件事。从下面的清单里找出确实属于这件事的内容。只选明确相关的，拿不准的不要选。
只输出 JSON：{"claims":["claim 编号"],"lines":["文件#L行号"],"pages":["people/名字.md"]}"""
FORGOTTEN_HEAD = "# FORGOTTEN.md\n\n<!-- 用户让助理忘掉的内容收在这里。这个文件不会带给助理，也不参与检索。 -->\n"
FORGET_DONE = "已经忘掉：{n} 条记忆和 {m} 处相关内容不再使用，也检索不到了。请简短告诉用户已经不记这件事了，不要复述被忘掉的内容。"
FORGET_NONE = "没有找到和这件事明确对应的记忆，什么都没有动。请如实告诉用户。"
FORGET_FAIL = "这次没能完成遗忘，记忆没有改动。请如实告诉用户稍后再试。"

# v1 4.3：置信度只用于展示
C0 = {"high": 0.90, "medium": 0.70, "low": 0.50}
DECAY = {"event": 0.0226, "preference": 0.00355, "correction": 0.00218, "fact": 0.00148}


def system_tz():
    """(时区名, 偏移量)。时区名从 /etc/localtime 的链接里取，取不到就用缩写。"""
    name = os.environ.get("TZ") or ""
    if not name:
        try:
            link = os.path.realpath("/etc/localtime")
            m = re.search(r"zoneinfo/(.+)$", link)
            name = m.group(1) if m else ""
        except Exception:
            name = ""
    return name or time.strftime("%Z") or "UTC"


class MemoryEngine:
    def __init__(self, home: str, opts: Optional[HostOptions] = None, model=None):
        self.home = home
        self.root = os.path.join(home, "memory")
        self.opts = opts or HostOptions()
        self.flags = engine_flags(self.opts)
        self.model = model
        self._tzinfo = None
        if self.opts.timezone and self.opts.timezone not in ("system", "local"):
            try:
                from zoneinfo import ZoneInfo
                self._tzinfo = ZoneInfo(self.opts.timezone)
            except Exception:
                self._tzinfo = None
        self.tz_name = self.opts.timezone if self._tzinfo is not None else system_tz()
        self.db = Database(os.path.join(home, "db", f"{NAME}.sqlite3"))

    # ================================================================ 基础
    def init_home(self) -> bool:
        for d in (self.home, self.root, os.path.join(self.home, "run"), os.path.join(self.home, "logs"),
                  os.path.join(self.home, "cache")):
            os.makedirs(d, exist_ok=True)
            try:
                os.chmod(d, 0o700)
            except OSError:
                pass
        return init_files(self.root, self.tz_name)

    def local_now(self) -> datetime:
        if self._tzinfo is not None:
            return datetime.now(self._tzinfo).replace(tzinfo=None, microsecond=0)
        return datetime.now().replace(microsecond=0)

    def tz_offset(self, t: datetime) -> str:
        try:
            if self._tzinfo is not None:
                off = t.replace(tzinfo=self._tzinfo).utcoffset()
            else:
                off = datetime.fromtimestamp(t.timestamp()).astimezone().utcoffset()
            mins = int(off.total_seconds() // 60)
        except Exception:
            mins = 0
        sign = "+" if mins >= 0 else "-"
        return f"{sign}{abs(mins) // 60:02d}:{abs(mins) % 60:02d}"

    def time_tag(self, t: datetime) -> str:
        """评测代码 time_tag 的格式，只把固定的 UTC 换成真实的偏移量和时区名（3.3 的 D1）。"""
        return f"[{t.strftime('%a %Y-%m-%d %H:%M:%S')} {self.tz_offset(t)}] [client_timezone={self.tz_name}]"

    def _state(self) -> dict:
        return self.db.get(STATE_KEY, {}) or {}

    def _memory(self, now: Optional[datetime], *, include_hidden=False) -> HostMemory:
        mem = HostMemory.open(self.root, self.flags, self._state(), self.db.messages(include_hidden=include_hidden),
                              db=self.db, host=self.opts, turns=self.db.turns())
        if now is not None:
            mem.now = now
        return mem

    # ================================================================ 收
    def record(self, role: str, text: str, ts: datetime, *, source="private", session_id="", turn_id="", cwd="",
               dedupe_key: Optional[str] = None) -> Optional[str]:
        if role not in ("user", "assistant"):
            role = "user" if role == "external" else "assistant"
        return self.db.add_message(role, text, ts, source=source, session_id=session_id, turn_id=turn_id, cwd=cwd,
                                   dedupe_key=dedupe_key)

    def open_turn(self, session_id: str, turn_id: str, ts: datetime):
        self.db.open_turn(session_id, turn_id, ts)

    def close_turn(self, session_id: str, turn_id: str, ts: datetime):
        self.db.close_turn(session_id, turn_id, ts)

    def close_stale_turns(self, session_id: str, ts: datetime) -> int:
        return self.db.close_stale_turns(session_id, ts)

    def turn_has_user(self, session_id: str, turn_id: str) -> bool:
        return self.db.turn_has_user(session_id, turn_id)

    def latest_open_turn(self, session_id: str) -> Optional[str]:
        r = self.db.conn.execute("SELECT turn_id FROM turns WHERE session_id=? AND closed_at IS NULL ORDER BY opened_at DESC LIMIT 1",
                                 (session_id,)).fetchone()
        return r[0] if r else None

    def ignore_turn(self, session_id: str, turn_id: str):
        """宿主自己发的、不是用户写的请求（比如 Codex 桌面版「替用户想下一句话」）：这一轮不记。"""
        ig = [x for x in (self.db.get("host.ignoredTurns", []) or []) if x != f"{session_id}|{turn_id}"]
        self.db.set("host.ignoredTurns", (ig + [f"{session_id}|{turn_id}"])[-200:])

    def turn_ignored(self, session_id: str, turn_id: str) -> bool:
        return f"{session_id}|{turn_id}" in (self.db.get("host.ignoredTurns", []) or [])

    def names(self) -> Tuple[Optional[str], Optional[str]]:
        """(怎么称呼用户, 助理叫什么)。还不知道的是 None。"""
        mem = self._memory(None)
        call = mem.user_name() or newmem.field(mem.read("USER.md"), "Name") or None  # 整理时名字可能只写进了「姓名」一栏
        return call, mem.agent_name()

    def turn_opened_at(self, session_id: str, turn_id: str) -> Optional[datetime]:
        t = self.db.turns().get((session_id, turn_id))
        return t["opened_at"] if t else None

    def enqueue_remember(self, content: str, ts: datetime) -> Tuple[bool, str]:
        text = one_line(content)
        if not text:
            return False, "没有要记的内容。"
        if looks_secret(text):  # 凭证不入库，排队表也是库（补规则）
            return False, "这类内容（密码、验证码、密钥、卡号）不能记，用户要求也不行。请直接向用户说明原因。"
        self.db.add_request(text, ts)
        return True, "已经交给后台，可以直接告诉用户记下了。"

    def enqueue_forget(self, topic: str, ts: datetime) -> int:
        return self.db.add_forget(one_line(topic), ts)

    def forget_result(self, seq: int) -> Optional[str]:
        r = self.db.forget_row(seq)
        return r["result"] if r and r["status"] != "pending" else None

    # ================================================================ 读
    def standing(self, now: datetime) -> str:
        return self._memory(now).standing()

    def notebook(self, now: datetime) -> Tuple[str, int]:
        mem = self._memory(now)
        if not mem.C("notebook"):
            return "", 0
        return mem.notebook()

    def notebook_block(self, now: datetime) -> str:
        """评测代码 _answer 里拼记事本那一段（nb_user + nb_label）。"""
        if self.opts.notebook_refresh == "nightly":
            p = os.path.join(self.home, "cache", "notebook.txt")
            return open(p, encoding="utf-8").read() if os.path.exists(p) else ""
        return self._notebook_text(self._memory(now))

    def _notebook_text(self, mem) -> str:
        if not mem.C("notebook"):
            return ""
        nb, _ = mem.notebook()
        if not nb:
            return ""
        text = NB_TITLE + "\n" + nb
        if mem.C("nb_label"):
            text = NB_LABEL + "\n" + text
        return text

    def session_context(self, now: datetime, *, with_notebook=True, host_note="") -> str:
        mem = self._memory(now)
        system = THREE_SECTIONS.replace("{standing}", mem.standing())
        if host_note:
            system = system.rstrip() + "\n\n" + host_note.strip()
        if with_notebook:
            nb = self.notebook_block(now) if self.opts.notebook_refresh == "nightly" else self._notebook_text(mem)
            if nb:
                system = system.rstrip() + "\n\n" + nb
        return system

    def recall(self, user_text: str, now: datetime) -> str:
        mem = self._memory(now)
        mem.standing()  # 让索引卡被截掉的行参与自动检索（评测里也是先拼常驻内容再检索）
        rc = mem.recall(user_text)
        return mask_secrets(rc) if mem.C("mask_read") else rc

    def runtime_context(self, user_text: str, now: datetime, *, answer_lang_hint: Optional[bool] = None) -> str:
        """评测代码 _answer 里拼「运行时上下文」的部分，原样；不含外面那对标签。"""
        mem = self._memory(now)
        mem.standing()
        rc = mem.recall(user_text)
        if mem.C("mask_read"):
            rc = mask_secrets(rc)
        runtime = self.time_tag(now)
        if mem.C("recall_v2"):
            runtime += f" （今天是{WEEK_CN[now.weekday()]}）"
        if mem.C("reltime"):
            rt = parse_reltime(user_text, now)
            if rt:
                runtime += "\n时间换算：" + "；".join(fmt_range(*x) for x in rt)
        if rc:
            runtime += "\n相关记忆：\n" + rc
        hint = self.opts.answer_lang_hint if answer_lang_hint is None else answer_lang_hint
        if mem.C("answer_lang") and hint:
            letters = [ch for ch in user_text if ch.isalpha()]
            if letters and sum(1 for ch in letters if ch.isascii()) / len(letters) > 0.8:
                runtime += LANG_HINT
        return runtime

    def search(self, queries: List[str], now: datetime) -> str:
        mem = self._memory(now)
        out = mem.search(queries if isinstance(queries, list) else [queries])
        return mask_secrets(out) if mem.C("mask_read") else out

    def get_file(self, path: str, from_line: int = 1, lines: int = 80, now: Optional[datetime] = None) -> str:
        mem = self._memory(now or self.local_now())
        out = mem.get_file(path, from_line, lines)
        return mask_secrets(out) if mem.C("mask_read") else out

    def explain(self, target: str, now: datetime) -> str:
        mem = self._memory(now)
        claims = mem.all_claims()
        t = str(target or "").strip().replace("`", "")
        claim = next((c for c in claims if c["id"] == t), None)
        loc = re.match(r"^(.+?)#L(\d+)$", t)
        if not claim and loc:
            claim = next((c for c in claims if c["path"] == loc.group(1) and c["line"] == int(loc.group(2))), None)
            if not claim:
                rel = mem._safe_rel(loc.group(1))
                lines = mem.read(rel).split("\n") if rel else []
                n = int(loc.group(2))
                line = lines[n - 1] if 0 < n <= len(lines) else ""
                score = _relevance(mem, [line])
                best = sorted(((score(c["text"]), c) for c in claims), key=lambda x: -x[0])
                claim = best[0][1] if best and best[0][0] >= 0.5 else None
                if not claim:
                    return f"{t} 这一行没有对应的已核实条目，说不出确切的出处。原文是：{line.strip() or '（空行）'}"
        if not claim:
            return f"找不到 {t} 对应的记忆。请给出 claim 编号，或者 MEMORY.md#L13 这样的定位。"
        msgs = {m["id"]: m for m in mem.messages}
        ev = "、".join(f"message:{s}" + (f" ({msgs[s]['ts'].strftime('%Y-%m-%d %H:%M')} {self.tz_name})" if s in msgs else "")
                      for s in claim["sources"]) or "（没有记录）"
        c0 = C0.get(claim["salience"], 0.5)
        try:
            days = max(0.0, (now - datetime.fromisoformat(claim["first_seen"][:19])).total_seconds() / 86400)
        except Exception:
            days = 0.0
        conf = c0 * math.exp(-DECAY.get(claim["kind"], 0.00148) * days)
        out = "\n".join([f"Claim: {claim['text']}",
                         f"- Kind: {claim['kind']} | Salience: {claim['salience']} | Speaker: {claim['speaker']} | Status: {claim['status']}",
                         f"- First learned: {claim['first_seen'][:10]}, Last reinforced: {claim['first_seen'][:10]}",
                         f"- Confidence: {conf:.2f}（初始 {c0:.2f}）",
                         f"- Recorded in: {claim['path']}#L{claim['line']}",
                         f"- Quote: \"{claim['quote']}\"",
                         f"- Evidence: {ev}"])
        return mask_secrets(out) if mem.C("mask_read") else out

    def understanding(self, now: datetime) -> dict:
        """理解清单的只读视图（docs/plans/deepen-understanding.md 3.7）：长期层、近几周、近几天、身份、近况，
        外加 stable_rev / recent_rev（长期层没变时，信的开头可以不重写）。按 now 当天的逻辑时间算过期，不调模型，不写文件。"""
        return self._memory(now).deep_view(now)

    # ================================================================ 后台
    def _before_call(self, tag):
        key = "calls." + self.local_now().strftime("%Y-%m-%d")
        if (self.db.get(key, 0) or 0) >= self.opts.max_calls_per_day:
            raise ModelTransientError("daily_cap", f"今天已经调了 {self.opts.max_calls_per_day} 次")
        self.db.incr(key)

    def _bind(self):
        llm.bind(self.model, self._before_call)

    def _save(self, mem: HostMemory):
        self.db.set(STATE_KEY, mem.dump_state())

    def next_due(self, wall_now: datetime) -> Optional[Tuple[datetime, str]]:
        mem = self._memory(None)
        mem._wall = wall_now
        ra = mem.retry_at()
        nd = mem.next_due()
        if ra and ra > wall_now:
            return (ra, "retry")
        return nd

    def advance(self, until: datetime) -> List[dict]:
        """把到点的流程按时间顺序做完。不抛异常：暂时性失败记下重试时间后返回。"""
        self._bind()
        mem = self._memory(None)
        if mem.now is None:
            mem.now = None  # 第一次：逻辑时钟从第一个到点的流程开始

        def on_job(item):
            self._save(mem)
            self.db.add_run(item["job"], item["logical_at"], item["status"],
                            {**item.get("detail", {}), "model_calls": item.get("model_calls", 0)}, time.time())
            if item["job"] == "nightly" and item["status"] == "ok" and self.opts.notebook_refresh == "nightly":
                self._write_notebook_cache(mem)

        report = mem.run_due(until, on_job=on_job)
        self._save(mem)
        return report

    def _write_notebook_cache(self, mem):
        p = os.path.join(self.home, "cache", "notebook.txt")
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with atomic_text(p) as f:
            f.write(self._notebook_text(mem))

    def has_pending_work(self, wall_now: datetime) -> bool:
        c = self.db.count_messages()
        if c["unbooked"] or self.db.open_turns() or self.db.pending_forgets():
            return True
        st = self._state()
        kv = st.get("kv") or {}
        if kv.get("ent.queue") or kv.get("host.retry"):
            return True
        last = kv.get("memory.lastDream")
        days = {m["ts"].strftime("%Y-%m-%d") for m in self.db.messages() if m["role"] == "user"}
        return any(not last or d > last for d in days)

    def process_forgets(self, now: datetime) -> int:
        """处理排队的遗忘（后台进程里最优先）。暂时性失败时留在队列里，抛给调用方。"""
        n = 0
        for row in self.db.pending_forgets():
            self._bind()
            mem = self._memory(now)
            try:
                result = forget(mem, row["topic"], now)
            except ModelTransientError:
                raise
            except Exception as e:
                mem.stats["errors"].append(f"forget: {e}")
                result = FORGET_FAIL
            self.db.finish_forget(row["seq"], "done", result)
            self._save(mem)
            if self.opts.notebook_refresh == "nightly":
                self._write_notebook_cache(self._memory(now))
            n += 1
        return n

    def status(self) -> dict:
        wall = self.local_now()
        st = self._state()
        kv = st.get("kv") or {}
        nd = None
        try:
            nd = self.next_due(wall)
        except Exception:
            pass
        out = {"messages": self.db.count_messages(), "open_turns": self.db.open_turns(),
               "entity_queue": len(kv.get("ent.queue") or []), "last_dream": kv.get("memory.lastDream"),
               "pending_requests": len(self.db.pending_requests()), "pending_forgets": len(self.db.pending_forgets()),
               "next_due": [iso(nd[0]), nd[1]] if nd else None, "retry": kv.get("host.retry"),
               "logical_now": st.get("now"), "calls_today": self.db.get("calls." + wall.strftime("%Y-%m-%d"), 0),
               "recent_runs": self.db.recent_runs(10)}
        if self.opts.deepen:  # 理解清单各状态的条数
            p = os.path.join(self.root, UNDERSTANDING)
            lst = parse_list(open(p, encoding="utf-8").read()) if os.path.exists(p) else None
            out["understanding"] = dict(deep_counts(lst), migrate=kv.get("deep.migrate")) if lst else {"in_use": 0, "migrate": kv.get("deep.migrate")}
        return out


# ==================================================================== 遗忘（v1 7.2，照 retrieval.mjs 的 forget 移植，加 v2 的范围）
def _relevance(mem, texts):
    gs = [g for g in (mem.grams(t) for t in texts if t) if g]

    def score(text):
        if not gs:
            return 0.0
        low = str(text).lower()
        return max(sum(1 for x in g if mem.has(low, x)) / len(g) for g in gs)
    return score


def forget(mem: HostMemory, topic: str, now: datetime) -> str:
    claims = mem.active_claims()
    entries = mem.memory_entries() + [e for e in mem.note_entries() if not e["claim"]]
    from .core.newmem_opt import PAGE_TYPES
    pages = [f"{t}/{f}" for t in PAGE_TYPES for f in mem.pages_in(t)]
    material = (f"要忘掉的事：{topic}\n\n已核实的记忆条目：\n" + ("\n".join(f"{c['id']} {c['text']}" for c in claims) or "（无）")
                + "\n\n文件里的行：\n" + ("\n".join(f"{e['path']}#L{e['line']} {e['text']}" for e in entries) or "（无）")
                + "\n\n人物和群组页：\n" + ("\n".join(pages) or "（无）"))
    res = llm.chat_json(FORGET_SYSTEM, material, tag="forget")
    res = res if isinstance(res, dict) else {}
    ids = {c["id"] for c in claims}
    doomed = {x for x in (res.get("claims") or []) if isinstance(x, str) and x in ids}
    by_loc = {f"{e['path']}#L{e['line']}": e for e in entries}
    lines = [{"path": by_loc[l]["path"], "text": by_loc[l]["text"]} for l in (res.get("lines") or []) if isinstance(l, str) and l in by_loc]
    page_list = [p for p in (res.get("pages") or []) if isinstance(p, str) and p in pages]
    if not doomed and not lines and not page_list:
        return FORGET_NONE
    allc = mem.all_claims()
    grew = True
    while grew:  # 被取代过的旧版本一并收走
        grew = False
        for c in allc:
            if c["id"] in doomed and c.get("supersedes") and c["supersedes"] not in doomed:
                doomed.add(c["supersedes"])
                grew = True
    dclaims = [c for c in allc if c["id"] in doomed]
    ctexts = [c["text"] for c in dclaims]
    same = _relevance(mem, [str(topic)] + ctexts + [l["text"] for l in lines])
    quotes = [re.sub(r"\s", "", c["quote"]) for c in dclaims]
    quotes = [q for q in quotes if len(q) >= 6]
    hide = set(s for c in dclaims for s in c["sources"])
    for m in mem.messages:
        if same(m["text"]) >= 0.6 or any(q in re.sub(r"\s", "", m["text"]) for q in quotes):
            hide.add(m["id"])
    for m in list(mem.messages):  # 每条被收起的用户消息，连同紧跟的助手回复
        if m["id"] in hide and m["role"] == "user":
            _, nx = mem._neighbors(m["id"])
            if nx is not None and nx["role"] == "assistant":
                hide.add(nx["id"])
    citations, archive = [], []
    files = ["MEMORY.md"] + [mem.note_rel(d) for d in mem.note_days()]
    for rel in files:
        src = mem.read(rel).split("\n")
        out = []
        i = 0
        while i < len(src):
            line = src[i]
            if re.match(r"^- \[\w+\|\w+\] ", line):
                end = i + 1
                while end < len(src) and re.match(r"^ {2}- ", src[end]):
                    end += 1
                block = src[i:end]
                cid = next((mm.group(1) for mm in (re.match(r"^ {2}- claim: (\S+)", b) for b in block) if mm), None)
                if cid and cid in doomed:
                    citations.append(f"{rel}#L{i + 1}")
                    archive += [f"<!-- from {rel}#L{i + 1} -->"] + block
                else:
                    out += block
                i = end
                continue
            body = line[2:].strip() if line.startswith("- ") else None
            hit = body is not None and (any(l["path"] == rel and l["text"] == body for l in lines) or any(body.startswith(t) for t in ctexts))
            if hit:
                citations.append(f"{rel}#L{i + 1}")
                archive += [f"<!-- from {rel}#L{i + 1} -->", line]
            else:
                out.append(line)
            i += 1
        if rel.startswith("memory/daily/"):  # 流水里因此变空的小节，连标题一起收走
            out = [l for j, l in enumerate(out) if not (l.startswith("## ") and (next((x for x in out[j + 1:] if x.strip()), "## ")).startswith("## "))]
        mem.write(rel, re.sub(r"\n{3,}", "\n\n", "\n".join(out)))
    for p in page_list:
        rel = f"memory/{p}"
        archive += [f"<!-- from {rel} -->", mem.read(rel).strip()]
        try:
            os.remove(mem.path(rel))
        except OSError:
            pass
        citations.append(rel)
    mem.render_indexes()
    fdir = "workspace/memory/forget"
    stamp = now.isoformat()
    mem.write(f"{fdir}/FORGOTTEN.md", (mem.read(f"{fdir}/FORGOTTEN.md") or FORGOTTEN_HEAD) + f"\n## {stamp}\n" + "\n".join(archive) + "\n")
    mem.write(f"{fdir}/pending.json", json.dumps({"claims": sorted(doomed), "citations": citations}, ensure_ascii=False, indent=2) + "\n")
    # 复盘和整体理解是从记忆派生出来的，可能提到这件事：清掉，下次复盘按剩下的内容重写
    ddir = mem.path("dreams")
    if os.path.isdir(ddir):
        for f in os.listdir(ddir):
            if re.match(r"^\d{4}-\d{2}-\d{2}\.md$", f):
                os.remove(os.path.join(ddir, f))
    from .core.newmem_opt import T
    if mem.C("deepen") and mem.deep_load() is not None:  # 理解清单是累积的：定点清掉依据被忘的条目再重新渲染，整份清空会把攒下的都丢掉
        mem.deep_forget(doomed, hide, same, quotes)
    else:
        mem.write("dreams/alignment/ALIGNMENT_SYNTHESIS.md", T["dreams/alignment/ALIGNMENT_SYNTHESIS.md"])
        if mem.C("deepen"):  # 开着但还没迁移过（或清单坏了）：照旧清空，USER 背景也清掉，之后的迁移就不会从这里导入被忘的内容
            mem.write("USER.md", newmem.set_section(mem.read("USER.md"), "Context", ""))
        if os.path.exists(mem.path(UNDERSTANDING)):  # 开关关着、但以前开过：清单不注入，也要定点清掉，免得再打开时被忘的内容回来
            mem.deep_forget(doomed, hide, same, quotes, render_file=False)
    mem.deep_scrub(same, quotes)  # 旧版备份、读坏了另存的清单：迁移会从这些里导入，一并清掉（从没开过 deepen 时这些文件都不存在）
    if mem.db is not None:
        mem.db.hide(sorted(hide))
    return FORGET_DONE.format(n=len(doomed), m=len(citations))
