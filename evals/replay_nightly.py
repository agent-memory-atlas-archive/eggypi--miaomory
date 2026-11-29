"""只重放每晚复盘的评测（docs/plans/deepen-understanding.md 6.2）。

复盘是末端流程：记账、关系整理、索引卡整理都不读它的产出，所以可以拿已经写好的记忆只重放复盘，新旧两臂成对比较。
做法：复制一份记忆目录 → 清空整体理解、USER 背景、往期复盘 → 按天依次调旧的（newmem_opt.nightly）或新的
（deepen.nightly_deep）复盘 → 可选：照原流程回答、判分（newmem_opt.answer + 评测的 run.judge）。原目录只读。

认两种记忆目录：
- 评测缓存（参考版 OptMemory 的格式）：目录里有 _state.json（消息在里面），例如 work_full500/out_*/opt/_work/<题号>/mem。
- 插件的数据目录：里面有 memory/ 和 db/miaomory.sqlite3（例如 ~/.miaomory）。数据库复制一份再打开。

整理模型（--curator）：
- fake（默认）：tests/support/fake_brain 的确定性回答，不联网，只验流程。
- claude / codex：照 evals/run_claude_eval.py、run_codex_eval.py 的办法，用本机的 `claude -p` / `codex exec`，
  走本机已经登录的账号（不要 API key）；模型和推理强度用 --model、--effort，默认 haiku / luna、low。
- lme：评测目录（MIAOMORY_LME_DIR，默认 ~/longmemeval_s）里的 llm.chat_json（GLM，凭证从 LME_ENV_FILE 读），
  和 93.4% 那次同一个整理员。
回答和判分（--answer）：评测目录的 llm.chat 回答、run.judge 判分，题目从 --questions 或评测数据里按题号找；
--curator fake 时用假回答、假判分，只验流程。

用法：
  python3 evals/replay_nightly.py --mem <目录> [--mem <目录> …] --out <输出目录> [--arms old,new] [--curator fake]
         [--from YYYY-MM-DD] [--to YYYY-MM-DD] [--answer [--questions 题目.json]]
"""
import argparse
import collections
import json
import os
import re
import shutil
import sys
import time
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
EVAL = os.path.expanduser(os.environ.get("MIAOMORY_LME_DIR", "~/longmemeval_s"))
sys.path[:0] = [os.path.join(ROOT, "src"), os.path.join(ROOT, "tests")]

from miaomory import deepen                                   # noqa: E402
from miaomory.config import DEEPEN, R12A, HostOptions          # noqa: E402
from miaomory.core import llm as shim                          # noqa: E402
from miaomory.core import newmem_opt                           # noqa: E402
from miaomory.core.newmem import T, set_section                # noqa: E402
from miaomory.core.newmem_opt import OptMemory                 # noqa: E402
from miaomory.deepen import DeepenMixin                        # noqa: E402
from miaomory.engine import MemoryEngine                       # noqa: E402
from miaomory.model import FakeModel                           # noqa: E402


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


# ==================================================================== 两臂
class Old(OptMemory):
    """旧臂：评测代码原样的复盘。"""


class New(DeepenMixin, OptMemory):
    """新臂：同一套记账和问答代码，只换复盘。"""

    def nightly(self, day):
        return self.nightly_deep(day)


def flags(arm):
    f = dict(R12A)
    if arm == "new":
        f.update(DEEPEN)
        f["deepen"] = True
        f["deep_weekly"] = True
    return f


# ==================================================================== 整理模型
class CountingModel:
    """照 run_claude_eval.py 的写法：按任务数调用次数，模型报了用量就加上。"""

    def __init__(self, inner, log=None):
        self.inner, self.name, self.log = inner, getattr(inner, "name", "model"), log  # log：每次调用的原始回复写进这个 jsonl
        self.calls, self.inp, self.out, self.secs, self.cost = 0, 0, 0, 0.0, 0.0
        self.by_task = collections.Counter()

    def complete(self, system, user, *, task):
        t0 = time.time()
        res = None
        try:
            res = self.inner.complete(system, user, task=task)
            return res
        finally:
            if self.log:
                with open(self.log, "a", encoding="utf-8") as f:
                    f.write(json.dumps({"task": task, "chars_in": len(user or ""), "response": res}, ensure_ascii=False, default=str) + "\n")
            self.calls += 1
            self.by_task[task] += 1
            self.secs += time.time() - t0
            u = getattr(self.inner, "last_usage", None) or {}
            self.inp += int(u.get("input_tokens") or 0)
            self.out += int(u.get("output_tokens") or 0)
            self.cost += float(u.get("cost_usd") or 0.0)
            if hasattr(self.inner, "last_usage"):
                self.inner.last_usage = None

    def stats(self):
        return {"calls": self.calls, "by_task": dict(self.by_task), "input_tokens": self.inp, "output_tokens": self.out,
                "seconds": round(self.secs, 1), "cost_usd": round(self.cost, 4)}


def curator(kind, home, model=None, effort=None):
    """整理模型。claude / codex 照 run_claude_eval.py、run_codex_eval.py：MIAOMORY_HOME 指到这份记忆的工作目录（只影响缓存和日志），
    模型从默认配置取、可用 --model / --effort 换，不设备选模型；登录用本机 claude / codex 自己存的。"""
    if kind == "fake":
        from support.fake_brain import brain
        return FakeModel(lambda task, system, user: brain(task, system, user))
    os.environ["MIAOMORY_HOME"] = home
    if kind == "claude":
        sys.path.insert(0, os.path.join(ROOT, "hosts", "claude"))
        from miaomory_claude import settings
        from miaomory_claude.print_model import ClaudePrintModel
        cfg = settings.load()
        cfg["claude"]["model"] = model or cfg["claude"]["model"]
        cfg["claude"]["effort"] = effort or cfg["claude"]["effort"]
        cfg["claude"]["fallback"] = []
        return ClaudePrintModel(cfg, home, log=lambda *a: log(os.path.basename(home), *a))
    if kind == "codex":
        sys.path.insert(0, os.path.join(ROOT, "hosts", "codex"))
        from miaomory_codex import settings
        from miaomory_codex.exec_model import CodexExecModel
        cfg = settings.load()
        cfg["model"]["name"] = model or cfg["model"]["name"]
        cfg["model"]["reasoning_effort"] = effort or cfg["model"]["reasoning_effort"]
        cfg["model"]["fallback"] = []
        return CodexExecModel(cfg, home, log=lambda *a: log(os.path.basename(home), *a))
    if kind == "lme":
        if not os.environ.get("LME_ENV_FILE"):
            sys.exit("--curator lme 要先设置 LME_ENV_FILE（评测用的 GLM key 所在的 .env 文件）")
        sys.path.insert(0, EVAL)
        import llm as glm

        class LmeModel:
            name = "lme-glm"

            def complete(self, system, user, *, task):
                return json.dumps(glm.chat_json(system, user, max_tokens=4000, tag=task, json_mode=True), ensure_ascii=False)
        return LmeModel()
    sys.exit(f"不认识的整理模型：{kind}")


# ==================================================================== 复制、清空、打开
def copy_db(src_db, dst_dir):
    """数据库连同 -wal、-shm 一起复制（只读原件），再在副本上打开。"""
    os.makedirs(dst_dir, exist_ok=True)
    for suf in ("", "-wal", "-shm"):
        if os.path.exists(src_db + suf):
            shutil.copy2(src_db + suf, os.path.join(dst_dir, os.path.basename(src_db) + suf))


def reset_understanding(root):
    """清空整体理解、理解清单、USER 背景、往期复盘、修复线程（重放从零开始）。"""
    syn = os.path.join(root, deepen.SYNTH)
    os.makedirs(os.path.dirname(syn), exist_ok=True)
    open(syn, "w", encoding="utf-8").write(T[deepen.SYNTH])
    open(os.path.join(root, deepen.REPAIR), "w", encoding="utf-8").write(T[deepen.REPAIR])
    for rel in (deepen.UNDERSTANDING, deepen.LEGACY, deepen.UNDERSTANDING.replace(".json", ".corrupt.json")):
        p = os.path.join(root, rel)
        if os.path.exists(p):
            os.remove(p)
    up = os.path.join(root, "USER.md")
    if os.path.exists(up):
        open(up, "w", encoding="utf-8").write(set_section(open(up, encoding="utf-8").read(), "Context", ""))
    dd = os.path.join(root, "dreams")
    for f in (os.listdir(dd) if os.path.isdir(dd) else []):
        if re.match(r"^\d{4}-\d{2}-\d{2}\.md$", f):
            os.remove(os.path.join(dd, f))


def reset_kv(mem):
    for k in ("night.pending", "deep.migrate", "deep.stale", "host.nightFail", "host.nightRetryAt"):
        mem.kv.pop(k, None)


def open_memory(src, dst, arm, *, db=None, reset=True):
    """复制 src 到 dst 再打开。返回 (记忆对象, 全部消息)。"""
    ign = shutil.ignore_patterns(".DS_Store", "*.tmp")
    if os.path.exists(os.path.join(src, "_state.json")):  # 评测缓存
        shutil.copytree(src, dst, ignore=ign)
        if reset:
            reset_understanding(dst)
        mem = (New if arm == "new" else Old).load_state(dst, flags(arm))
        msgs = list(mem.messages)
    else:
        if os.path.isdir(os.path.join(src, "memory")) and os.path.isdir(os.path.join(src, "db")):  # 插件的数据目录（home）
            mroot, db = os.path.join(src, "memory"), db or os.path.join(src, "db", "miaomory.sqlite3")
        else:  # 直接给的 memory 目录：数据库默认在它旁边的 db/
            mroot, db = src, db or os.path.join(os.path.dirname(src.rstrip("/")), "db", "miaomory.sqlite3")
        if not os.path.exists(db):
            sys.exit(f"找不到数据库：{db}")
        shutil.copytree(mroot, os.path.join(dst, "memory"), ignore=ign)
        copy_db(db, os.path.join(dst, "db"))
        if os.path.basename(db) != "miaomory.sqlite3":
            for suf in ("", "-wal", "-shm"):
                p = os.path.join(dst, "db", os.path.basename(db) + suf)
                if os.path.exists(p):
                    os.replace(p, os.path.join(dst, "db", "miaomory.sqlite3" + suf))
        if reset:
            reset_understanding(os.path.join(dst, "memory"))
        e = MemoryEngine(dst, HostOptions(timezone="UTC", deepen=arm == "new"))
        mem = e._memory(None)
        msgs = list(mem._all)
    reset_kv(mem)
    return mem, msgs


def replay(mem, msgs, days, on_night=None):
    """按天依次复盘：每一晚只看到那天 23:30 之前的消息，逻辑时钟就是那一刻。"""
    out = []
    for d in days:
        mem.now = datetime.fromisoformat(d + "T23:30:00")
        mem._wall = mem.now
        mem.messages = [m for m in msgs if m["ts"] <= mem.now]
        f0 = dict(shim.FAILURES)
        mem._deep_detail = None
        mem.nightly(d)
        failed = {k: v - f0.get(k, 0) for k, v in shim.FAILURES.items() if v != f0.get(k, 0)}
        item = {"day": d, "failed": failed, "deep": getattr(mem, "_deep_detail", None)}
        out.append(item)
        if on_night:
            on_night(item)
    mem.messages = list(msgs)
    return out


def user_days(msgs, frm=None, to=None):
    ds = sorted({m["ts"].strftime("%Y-%m-%d") for m in msgs if m["role"] == "user"})
    return [d for d in ds if (not frm or d >= frm) and (not to or d <= to)]


# ==================================================================== 回答和判分
def answer_and_judge(mem, items, qdate, fake):
    if fake:
        shim.chat = lambda msgs, **k: {"content": "（假回答：只验流程）"}

        def judge(it, ans):
            return False, "fake"
    else:
        sys.path.insert(0, EVAL)
        import llm as glm
        import run as lme
        shim.chat = glm.chat
        judge = lme.judge
    res = []
    for it in items:
        ans, trace = newmem_opt.answer(mem, it["question"], qdate)
        ok, raw = judge(it, ans)
        res.append({"qid": it.get("question_id"), "type": it.get("question_type"), "correct": bool(ok), "response": ans[:400],
                    "synthesis_chars": len(mem.read(deepen.SYNTH))})
    return res


def find_questions(qfile, qid):
    if qfile:
        data = json.load(open(qfile, encoding="utf-8"))
    else:
        p = os.path.join(EVAL, "data", "longmemeval_s_cleaned.json")
        data = json.load(open(p, encoding="utf-8")) if os.path.exists(p) else []
    return [x for x in data if x.get("question_id") == qid]


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--mem", action="append", required=True, help="记忆目录（只读），可给多个")
    ap.add_argument("--db", help="插件格式时数据库的位置（默认 <home>/db/miaomory.sqlite3）")
    ap.add_argument("--out", required=True)
    ap.add_argument("--arms", default="old,new")
    ap.add_argument("--curator", default="fake", choices=["fake", "claude", "codex", "lme"])
    ap.add_argument("--model")
    ap.add_argument("--effort")
    ap.add_argument("--from", dest="frm")
    ap.add_argument("--to")
    ap.add_argument("--answer", action="store_true")
    ap.add_argument("--questions")
    a = ap.parse_args()
    out = os.path.abspath(a.out)
    os.makedirs(out, exist_ok=True)
    summary = []
    for src in a.mem:
        src = os.path.abspath(os.path.expanduser(src))
        name = os.path.basename(os.path.dirname(src)) if os.path.basename(src) == "mem" else os.path.basename(src)
        for arm in [x for x in a.arms.split(",") if x]:
            dst = os.path.join(out, name, arm)
            if os.path.exists(dst):
                shutil.rmtree(dst)
            mem, msgs = open_memory(src, dst, arm, db=a.db)
            model = CountingModel(curator(a.curator, dst, a.model, a.effort))
            shim.bind(model, None)
            days = user_days(msgs, a.frm, a.to)
            t0 = time.time()
            nights = replay(mem, msgs, days, on_night=lambda it: log(name, arm, it["day"], "failed" if it["failed"] else "ok",
                                                                     (it["deep"] or {}).get("added", "") if it["deep"] else ""))
            row = {"mem": name, "arm": arm, "days": len(days), "nights": nights, "model": model.stats(),
                   "seconds": round(time.time() - t0, 1), "synthesis_chars": len(mem.read(deepen.SYNTH)),
                   "content_failures": sum(sum(n["failed"].values()) for n in nights)}
            if arm == "new":
                lst = deepen.parse_list(mem.read(deepen.UNDERSTANDING)) or deepen.empty()
                row["understanding"] = deepen.counts(lst)
                row["rejected_why"] = mem.stats.get("deep_why", {})
            if a.answer:
                qid = name
                items = find_questions(a.questions, qid)
                if not items and a.curator == "fake":
                    items = [{"question_id": qid, "question": "用户看重什么？", "answer": "—", "question_type": "fake"}]
                qdate = datetime.fromisoformat(items[0]["question_date"]) if items and items[0].get("question_date") and \
                    re.match(r"^\d{4}-\d{2}-\d{2}", str(items[0]["question_date"])) else (mem.now or datetime.now())
                row["answers"] = answer_and_judge(mem, items, qdate, a.curator == "fake")
            summary.append(row)
            log(name, arm, "done", row["model"]["calls"], "calls", row["synthesis_chars"], "chars")
    json.dump(summary, open(os.path.join(out, "summary.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    for r in summary:
        acc = ""
        if r.get("answers"):
            acc = f" correct {sum(x['correct'] for x in r['answers'])}/{len(r['answers'])}"
        print(f"{r['mem']:<24} {r['arm']:<4} days {r['days']:>3} calls {r['model']['calls']:>3} "
              f"content_fail {r['content_failures']:>2} synthesis {r['synthesis_chars']:>5}{acc}")
    print("summary:", os.path.join(out, "summary.json"))


if __name__ == "__main__":
    main()
