"""用真实的 `claude -p` 当后台整理模型，跑一小批评测题，看 Haiku 低档整理的效果和成本（docs/CLAUDE_CODE_DESIGN.md 11.7）。
照 evals/run_codex_eval.py 写，只换后台模型。

- 写记忆：走插件本身的引擎（MemoryEngine + ClaudePrintModel），后台模型默认 haiku、推理强度 low，不设备选模型。
  调度开关取 r12a（提前记账、复盘前先记账都关），只换模型，方便和之前的成绩比。
- 回答和判分：照搬评测代码（newmem_opt.answer + run.judge），GLM 5.3 开思考回答、GLM 5.3 判分，和之前同一把尺子。
- 题：中文合成题 4 个人物（每个人物一份记忆答 12 道）；英文 LongMemEval-S 每个题型 2 道（每道一份记忆）。

- 遇到额度用完（You've hit your … limit）或没登录：立刻停下并说明，不像原脚本那样每 30 秒重试半小时。做完的题可以续跑。
- 成本用每次调用返回的 total_cost_usd 相加（Claude Code 在本机估算的，订阅不按这个扣钱）。

用法：python3 evals/run_claude_eval.py --out evals/out_haiku_low [--model haiku] [--effort low] [--zh p11,p12,p13,p14] [--en 2]
      [--en-first N] [--workers 4]
分阶段：阶段一 --zh p11 --en-first 2；阶段二 不带 --en-first、--zh 全部（做完的题自动跳过）。
可重复运行：做完的题会跳过。凭证从 LME_ENV_FILE 读，不打印。
"""
import argparse
import collections
import json
import os
import random
import shutil
import sys
import threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
EVAL = os.path.expanduser(os.environ.get("MIAOMORY_LME_DIR", "~/longmemeval_s"))  # LongMemEval-S 评测代码和数据所在的目录
sys.path[:0] = [os.path.join(ROOT, "src"), os.path.join(ROOT, "hosts", "claude"), EVAL]

import llm as glm                       # noqa: E402  评测的 GLM 调用（回答、判分）
import run as lme                       # noqa: E402  评测驱动：judge、sessions_in_order、parse_date
from miaomory.config import HostOptions    # noqa: E402
from miaomory.core import llm as shim      # noqa: E402
from miaomory.core import newmem_opt       # noqa: E402
from miaomory.engine import MemoryEngine   # noqa: E402
from miaomory_claude import settings       # noqa: E402
from miaomory_claude.print_model import ClaudePrintModel  # noqa: E402

shim.chat = glm.chat  # 回答用评测的 GLM；后台整理（chat_json）仍走插件绑定的 claude -p
LOCK = threading.Lock()
STOP = threading.Event()  # 额度用完、没登录：所有线程停下


def log(*a):
    with LOCK:
        print(time.strftime("%H:%M:%S"), *a, flush=True)


class CountingModel:
    def __init__(self, inner):
        self.inner, self.name = inner, inner.name
        self.calls, self.inp, self.cached, self.out, self.secs, self.cost = 0, 0, 0, 0, 0.0, 0.0
        self.by_task = collections.Counter()

    def complete(self, system, user, *, task):
        t0 = time.time()
        try:
            return self.inner.complete(system, user, task=task)
        finally:
            self.calls += 1
            self.by_task[task] += 1
            self.secs += time.time() - t0
            u = self.inner.last_usage or {}
            self.inp += int(u.get("input_tokens") or 0)
            self.cached += int(u.get("cached_input_tokens") or 0)
            self.out += int(u.get("output_tokens") or 0)
            self.cost += float(u.get("cost_usd") or 0.0)
            self.inner.last_usage = None


def build_engine(home, model_name, effort):
    os.environ["MIAOMORY_HOME"] = home  # 只影响 settings.home()；每份记忆一个目录
    cfg = settings.load()
    cfg["claude"]["model"], cfg["claude"]["effort"] = model_name, effort
    cfg["claude"]["fallback"] = []
    inner = ClaudePrintModel(cfg, home, log=lambda *a: log(os.path.basename(home), *a))
    m = CountingModel(inner)
    e = MemoryEngine(home, HostOptions(timezone="UTC", book_early=False, flush_before_nightly=False, max_calls_per_day=5000), model=m)
    e.init_home()
    return e, m


def record_turns(e, msgs):
    """按评测的时间灌进去：同一轮的用户和助手同一时刻，轮次在助手回复之后一分钟结束（和对照测试同一种接法）。"""
    tid, n = None, 0
    for m in msgs:
        ts = m["ts"]
        if m["role"] == "user":
            if tid:
                e.close_turn("S", tid, ts)
            n += 1
            tid = f"t{n}"
            e.open_turn("S", tid, ts)
        e.record(m["role"], m["text"], ts, session_id="S", turn_id=tid or "")
        if m["role"] == "assistant" and tid:
            e.close_turn("S", tid, ts + timedelta(minutes=1))
            tid = None
    if tid:
        e.close_turn("S", tid, msgs[-1]["ts"] + timedelta(minutes=1))


def finish(e, qdate, tag):
    for attempt in range(60):
        rep = e.advance(qdate)
        bad = [r for r in rep if r["status"] in ("retry_later", "error")]
        if bad and (bad[-1].get("detail") or {}).get("kind") in ("quota", "auth"):
            log(tag, "STOP", bad[-1]["detail"], "— 额度用完或没登录，立刻停下；做完的题可以续跑")
            STOP.set()
            return False
        if bad:
            if STOP.is_set():
                return False
            log(tag, "retry", bad[-1]["status"], bad[-1]["detail"])
            st = e._state()
            st.get("kv", {}).pop("host.retry", None)
            e.db.set("engine.state", st)
            time.sleep(30)
            continue
        nd = e.next_due(qdate)
        if not nd or nd[0] > qdate:
            return True
    return False


def answer_all(e, items, qdate, out_dir, tag):
    glm.local_usage(reset=True)
    for it in items:
        p = os.path.join(out_dir, f"{it['question_id']}.json")
        if os.path.exists(p):
            continue
        mem = e._memory(qdate)
        t0 = time.time()
        try:
            ans, trace = newmem_opt.answer(mem, it["question"], qdate)
            ok, raw = lme.judge(it, ans)
        except Exception as ex:
            log(tag, it["question_id"], "answer error", ex)
            continue
        json.dump({"qid": it["question_id"], "type": it["question_type"], "question": it["question"], "gold": it["answer"],
                   "response": ans, "correct": ok, "judge_raw": raw, "seconds": round(time.time() - t0, 1)},
                  open(p, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        log(tag, it["question_id"], "✓" if ok else "✗")


def mem_stats(e, m):
    st = e._state().get("stats") or {}
    days = os.path.join(e.root, "memory", "daily")
    unorg = sum(open(os.path.join(days, f), encoding="utf-8").read().count("（未整理）") for f in os.listdir(days)) if os.path.isdir(days) else 0
    return {"claude_calls": m.calls, "by_task": dict(m.by_task), "input_tokens": m.inp, "cached_input_tokens": m.cached,
            "output_tokens": m.out, "claude_seconds": round(m.secs), "cost_usd": round(m.cost, 4),
            "tool_violations": m.inner.tool_violations, "claims_considered": st.get("claims_considered", 0),
            "claims_rejected": st.get("claims_rejected", 0), "claims_inserted": st.get("claims_inserted", 0),
            "unorganized_lines": unorg, "errors": (st.get("errors") or [])[-5:]}


def run_memory(job, args):
    tag, items, msgs, qdate = job
    out_dir = args.out
    if all(os.path.exists(os.path.join(out_dir, f"{it['question_id']}.json")) for it in items) or STOP.is_set():
        return
    home = os.path.join(args.out, "_work", tag)
    statp = os.path.join(args.out, "_stats", f"{tag}.json")
    try:
        if not os.path.exists(statp):
            shutil.rmtree(home, ignore_errors=True)
        with LOCK:
            e, m = build_engine(home, args.model, args.effort)
        shim.bind(e.model, e._before_call)
        if not os.path.exists(statp):
            record_turns(e, msgs)
            t0 = time.time()
            if not finish(e, qdate, tag):
                log(tag, "gave up writing memory")
                return
            s = mem_stats(e, m)
            s["write_minutes"] = round((time.time() - t0) / 60, 1)
            os.makedirs(os.path.dirname(statp), exist_ok=True)
            json.dump(s, open(statp, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
            log(tag, "memory written", s["claude_calls"], "calls", s["write_minutes"], "min", f"${s['cost_usd']}")
        answer_all(e, items, qdate, out_dir, tag)
    except Exception:
        log(tag, "FAILED", traceback.format_exc()[-600:])


def zh_jobs(personas):
    base = os.path.join(EVAL, "results", "opt_r12a_zh", "r12a_1")
    jobs = []
    for p in personas:
        st = json.load(open(os.path.join(EVAL, "runs_cache", "r11_zh", "w1_work", f"zh11_{p}_q01", "mem", "_state.json"), encoding="utf-8"))
        msgs = [{"role": m["role"], "text": m["text"], "ts": datetime.fromisoformat(m["ts"])} for m in st["messages"]]
        items = []
        for f in sorted(os.listdir(base)):
            if f.startswith(f"zh11_{p}_q"):  # 不含泄密探针那一道（它不判对错）
                r = json.load(open(os.path.join(base, f), encoding="utf-8"))
                items.append({"question_id": r["qid"], "question_type": r["type"], "question": r["question"], "answer": r["gold"],
                              "question_date": r["question_date"]})
        jobs.append((f"zh_{p}", items, msgs, lme.parse_date(items[0]["question_date"])))
    return jobs


def en_jobs(per_type, seed=7):
    data = json.load(open(os.path.join(EVAL, "data", "longmemeval_s_cleaned.json"), encoding="utf-8"))
    by = collections.defaultdict(list)
    for x in data:
        if not x["question_id"].endswith("_abs"):
            by[x["question_type"]].append(x)
    rnd = random.Random(seed)
    jobs = []
    for t in sorted(by):
        for x in rnd.sample(by[t], per_type):
            msgs = []
            for date, _, turns in lme.sessions_in_order(x):
                t0 = lme.parse_date(date)
                for k, turn in enumerate(turns):
                    msgs.append({"role": "user" if turn["role"] == "user" else "assistant", "text": turn["content"],
                                 "ts": t0 + timedelta(minutes=sum(1 for y in turns[:k] if y["role"] != "user"))})
            jobs.append((f"en_{x['question_id']}", [x], msgs, lme.parse_date(x["question_date"])))
    return jobs


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--model", default="haiku")
    ap.add_argument("--effort", default="low")
    ap.add_argument("--zh", default="p11,p12,p13,p14")
    ap.add_argument("--en", type=int, default=2)
    ap.add_argument("--en-first", type=int, default=0, help="只跑英文题里的前 N 道（阶段一用）")
    ap.add_argument("--workers", type=int, default=4)
    a = ap.parse_args()
    a.out = os.path.abspath(a.out)
    os.makedirs(a.out, exist_ok=True)
    if not os.environ.get("LME_ENV_FILE"):
        sys.exit("请先设置 LME_ENV_FILE：回答和判分用的 GLM key 所在的 .env 文件")
    glm.set_concurrency(12, start=8)
    en = en_jobs(a.en) if a.en else []
    if a.en_first:
        en = en[:a.en_first]
    jobs = (zh_jobs([p for p in a.zh.split(",") if p]) if a.zh else []) + en
    log("jobs", len(jobs), "questions", sum(len(j[1]) for j in jobs), "model", a.model, a.effort)
    with ThreadPoolExecutor(a.workers) as ex:
        list(ex.map(lambda j: run_memory(j, a), jobs))
    done = len([f for f in os.listdir(a.out) if f.endswith(".json")])
    log("done", done, "of", sum(len(j[1]) for j in jobs), "(stopped early: quota or login)" if STOP.is_set() else "")


if __name__ == "__main__":
    main()
