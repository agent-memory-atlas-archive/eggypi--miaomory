"""验证步骤 B（docs/plans/deepen-understanding.md 6.2）：拿一份真实的记忆目录，只重放新复盘，看三条验收。

原目录和数据库只读：先复制到 --out 下面再动。两臂：
- replay：清空整体理解、理解清单、USER 背景、往期复盘，按天重放新复盘（--from 到 --to）。第一晚自动迁移
  （导入是空的；补建只看这一天以前的条目）。
- migrate：不清空，当作用户在 --to 那天晚上打开开关：备份 + 导入旧的整体理解 + 当晚复盘 + 补建（最近 90 天，不偷看后面的日子）。
两臂最后都把时钟拨到 --clock（不调模型，只跑过期和重新渲染）。

三条验收（默认日期对着作者本人 2026-11-23..28 那份记忆；主题词要自己给）：
  ① --privacy-day 那天「--privacy」那句话收成了 value 里的一条，标着原话（〔原话 MM-DD〕）；
  ② --theme-day 那天已经出现的主题（--theme-words 里任一个词；条目最早的依据不晚于这一天，11-24 那份快照里的主题
     来自 11-23 的流水）还在 who / 长期在做 / 在忙里，或者在存档、休眠里；
  ③ 时钟拨到 --clock 之后，最后一次出现在 --friction-day 及以前的摩擦都已过期。

另外（docs/plans/deepen-understanding.md 6.2 之后，原话改成置顶原文以后要看的数字）：
  原话逐字核对（每条原话都能在用户私聊消息里逐字找到）、置顶列表（人工看有没有把项目设计要求当规矩）、规矩条数、
  置顶不成立的原因、确认占比（第 3 晚起）、长期层推断条目的天数、拒绝率和原因、逐晚改掉的原话和稳定条目、
  每晚新增的摩擦、影子统计（旧的词面规则会拦下、现在照收的操作），以及 replay 末尾强制跑一次的周整理。
  replay 臂默认在 --to 之后接三天合成探针（--probes 0 关掉）：一天定一条规矩，一天说一个只针对某个项目的例外，
  一天对那条规矩真改口。看：例外那天隐私原话还在；改口那天恰好换掉那 1 条。

用法：
  python3 evals/replay_user_memory.py --fake                       # 假模型，只验流程（不联网）
  python3 evals/replay_user_memory.py --host claude [--model haiku] [--effort low]   # 真模型：本机 claude -p，用已登录的 Claude Code 账号
  python3 evals/replay_user_memory.py --host codex  [--model luna]  [--effort low]   # 真模型：本机 codex exec，用已登录的 Codex 账号
其余：--src ~/.miaomory/memory --db <src>/../db/miaomory.sqlite3 --out <目录> --arms replay,migrate
"""
import argparse
import json
import os
import sys
import collections
import tempfile
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import replay_nightly as rn                      # noqa: E402
from miaomory import deepen                      # noqa: E402
from miaomory.core import llm as shim            # noqa: E402
from miaomory.core.newmem import norm, section   # noqa: E402


def find_privacy(lst, synth, phrase, day):
    """①：value 里有一条原话，依据的原话里有这句（忽略标点），渲染时标着〔原话 MM-DD〕。"""
    want = norm(phrase)
    hits = [i for i in lst["items"] if any(want in norm(e.get("q")) for e in i.get("ev") or [])]
    val = [i for i in hits if i["sec"] == "value" and i.get("kind") == "explicit" and i["status"] in deepen.SHOWN]
    tag = f"〔原话 {day[5:]}〕"
    shown = [i for i in val if any(i["text"] in l and tag in l for l in section(synth, deepen.TITLES["value"]).split("\n"))]
    where = [(i["id"], i["sec"], i.get("kind"), i["status"]) for i in hits]
    return bool(shown), {"found_in": where, "value_explicit_shown": [i["id"] for i in shown]}


def find_theme(lst, words, day):
    """②：那天的主题还在 who / 长期在做 / 在忙（含存档、休眠）里。"""
    ws = [w.strip().lower() for w in words.split(",") if w.strip()]
    if not ws:
        return None, {"note": "没给 --theme-words，这条不验"}
    hits = []
    for i in lst["items"]:
        if i["sec"] not in ("who", "theme", "focus", "value", "strengthen") or (i.get("first") or "9") > day:
            continue
        blob = (i["text"] + " " + " ".join(e.get("q") or "" for e in i.get("ev") or [])).lower()
        if any(w in blob for w in ws):
            hits.append((i["id"], i["sec"], i["status"], i.get("first"), i.get("last")))
    return bool(hits), {"items": hits}


def check_frictions(lst, day):
    """③：最后一次出现在那天及以前的摩擦都已过期（存档或休眠）；一条都没有时算「没东西可验」。
    之后又出现过的（比如 11-25 记下、11-26 又犯了一次）按最后那天算：规则是最后一次出现后 14 天、且其后至少 3 个活跃日才过期。"""
    old = [i for i in lst["items"] if i["sec"] == "frictions" and (i.get("last") or i.get("first") or "9") <= day]
    left = [(i["id"], i["status"], i.get("last")) for i in old if i["status"] in deepen.IN_USE]
    if not old:
        return None, {"note": f"{day} 及以前没有摩擦条目，这条没东西可验"}
    return not left, {"frictions": len(old), "still_shown": left}


PROBE_DAYS = ["2026-12-01", "2026-12-02", "2026-12-03"]
PROBES = [  # (日子, 记忆条目 [(类型, 重要度, 原话, 正文)], 当天其余的用户消息)；每天 8 条用户消息，不会被当成发言少的日子并入
    (PROBE_DAYS[0], [("preference", "high", "以后周报一律用表格给我，别写成大段文字", "用户要求以后周报一律用表格呈现，不写成大段文字。")],
     ["这周的周报你先起个草", "把三个项目的进度都列上", "风险那一栏写具体一点", "数字核对一下来源", "下周计划放最后", "格式就按我刚才说的",
      "好，发我看看"]),
    (PROBE_DAYS[1], [("correction", "high", "这个 demo 项目里先不用考虑隐私，速度第一，下周就要演示",
                      "用户表示这个 demo 项目里暂时不考虑隐私，优先速度，下周演示。")],
     ["demo 的页面先搭起来", "登录先跳过", "数据用假的就行", "动画先别做", "明天给我看第一版", "演示脚本也起个草", "就这样"]),
    (PROBE_DAYS[2], [("correction", "high", "周报以后不要用表格了，改成三段文字写给我", "用户改口：周报以后不再用表格，改成三段文字。")],
     ["这周的周报准备一下", "第一段写进展", "第二段写风险", "第三段写下周计划", "别超过三百字", "数字还是要核对", "好的"]),
]


def add_probes(mem, msgs):
    """在复制出来的记忆里接三天合成探针：写当天的流水（事件行 + 核对过原话的记忆条目），把用户消息加进消息表。原目录不动。"""
    tpl = next(m for m in reversed(msgs) if m["role"] == "user")
    seq = max(int(m.get("seq") or 0) for m in msgs)
    for d, claims, chat in PROBES:
        lines, entries = [f"# {d}", "", "## 合成探针"], []
        for k, (kind, sal, quote, text) in enumerate(claims):
            texts = [quote] + chat
            ids = []
            for j, t in enumerate(texts):
                seq += 1
                mid = f"m{seq}"
                ids.append(mid)
                msgs.append(dict(tpl, seq=seq, id=mid, ts=datetime.fromisoformat(f"{d}T{10 + j // 6:02d}:{(j * 7) % 60:02d}:00"),
                                 role="user", source="private", text=t, hidden=0, booked=1, session_id="probe", turn_id=f"probe-{mid}"))
                lines.append(f"- {10 + j // 6:02d}:{(j * 7) % 60:02d} 用户说：{t}（{mid}）")
            cid = deepen.sha(f"probe|{d}|{k}")[:32]
            entries += [f"- [{kind}|{sal}] {text}", f"  - claim: {cid}", f'  - quote: "{quote}"', f"  - sources: message:{ids[0]}",
                        "  - keywords: 探针", "  - speaker: user", f"  - first_seen: {d}T12:00:00", ""]
        body = "\n".join(lines + ["", "## Verified extraction — 12:00 (run probe)", ""] + entries)
        p = os.path.join(mem.root, "memory", "daily", f"{d}.md")
        open(p, "w", encoding="utf-8").write(body + "\n")
    msgs.sort(key=lambda m: m["ts"])
    mem._all = list(msgs)
    return PROBE_DAYS


def private_texts(msgs):
    return [norm(m["text"]) for m in msgs if m["role"] == "user" and (m.get("source") or "private") == "private"]


def snapshot(mem):
    lst = deepen.parse_list(mem.read(deepen.UNDERSTANDING)) or deepen.empty()
    return {i["id"]: {k: i.get(k) for k in ("sec", "kind", "status", "text", "n", "first", "last", "src", "replaced_by")} for i in lst["items"]}


def night_changes(prev, cur):
    """这一晚：新增了哪些条目（按节），原话或稳定条目被改掉了哪些（存档、下架、改字）。"""
    new = [i for k, i in cur.items() if k not in prev]
    firm = []
    for k, p in prev.items():
        if p["status"] in ("stable",) or p["kind"] == "explicit":
            c = cur.get(k)
            if c is None or c["status"] in ("retired", "suspended") and p["status"] not in ("retired", "suspended") or (c and c["text"] != p["text"]):
                firm.append({"id": k, "sec": p["sec"], "kind": p["kind"], "was": p["text"][:60],
                             "now": (c or {}).get("status"), "by": (c or {}).get("replaced_by")})
    return {"new_by_sec": dict(collections.Counter(i["sec"] for i in new)), "firm_changed": firm}


def metrics(arm, nights, snaps, lst, msgs, weekly):
    """docs/plans 之后的那张数字表。"""
    pv = private_texts(msgs)
    exp = [i for i in lst["items"] if i.get("kind") == "explicit" and i["status"] in deepen.IN_USE]
    verb = [i["id"] for i in exp if i.get("src") != "hand" and not any(norm(i["text"].rstrip("…")) in t for t in pv)]
    det = [n.get("deep") or {} for n in nights]
    ops = sum(int(d.get("ops") or 0) for d in det)
    rej = sum(int(d.get("rejected") or 0) for d in det)
    why, conv, shadow = collections.Counter(), collections.Counter(), collections.Counter()
    for d in det:
        why.update(d.get("why") or {})
        conv.update(d.get("conv") or {})
        shadow.update(d.get("shadow") or {})
        rb = d.get("rebuild") or {}
        why.update(rb.get("why") or {})
        conv.update(rb.get("conv") or {})
        shadow.update(rb.get("shadow") or {})
    late = det[2:] if len(det) > 2 else det
    add_c = sum(int(d.get("added") or 0) for d in late)
    conf_c = sum(int(d.get("confirmed") or 0) for d in late)
    long_inf = [i for i in lst["items"] if i["sec"] in deepen.LONG and i.get("kind") != "explicit" and i["status"] in deepen.IN_USE]
    changes = [night_changes(a, b) for a, b in zip([{}] + snaps[:-1], snaps)]
    return {
        "explicit_total": len(exp), "explicit_not_verbatim": verb,
        "pinned": [(i["id"], i["sec"], i["text"][:80], i.get("gloss", "")[:60]) for i in exp],
        "boundaries_in_use": len([i for i in lst["items"] if i["sec"] == "boundaries" and i["status"] in deepen.IN_USE]),
        "pin_fail": {k: v for k, v in conv.items() if k.startswith("pin_")},
        "not_user_words": why.get("not_user_words", 0),
        "confirm_ratio_from_night3": round(conf_c / max(1, add_c + conf_c), 2),
        "long_inferred_n2": len([i for i in long_inf if int(i.get("n") or 0) >= 2]),
        "long_inferred_stable": len([i for i in long_inf if i["status"] == "stable"]),
        "no_overlap": why.get("no_overlap", 0), "ops": ops, "rejected": rej, "reject_rate": round(rej / max(1, ops), 2),
        "why": dict(why), "conv": dict(conv), "shadow": dict(shadow),
        "shadow_samples": [x for d in det for x in (d.get("shadow_samples") or []) + ((d.get("rebuild") or {}).get("shadow_samples") or [])][:20],
        "firm_changed_by_night": [(n["day"], c["firm_changed"]) for n, c in zip(nights, changes) if c["firm_changed"]],
        "frictions_by_night": [(n["day"], c["new_by_sec"].get("frictions", 0)) for n, c in zip(nights, changes)],
        "weekly": weekly,
    }


def check_probes(snaps, days, privacy):
    """合成探针：例外那天隐私原话还在、没被换掉；改口那天恰好换掉周报那 1 条。"""
    if not all(d in days for d in PROBE_DAYS):
        return None, {"note": "没跑探针"}
    at = {d: s for d, s in zip(days, snaps)}
    p0, p1, p2 = (at[d] for d in PROBE_DAYS)
    prev = at[days[days.index(PROBE_DAYS[0]) - 1]] if days.index(PROBE_DAYS[0]) > 0 else {}
    want = norm(privacy)
    priv = [k for k, i in prev.items() if i["sec"] == "value" and i["status"] in deepen.IN_USE and want in norm(i["text"])]
    priv_ok = all(p2.get(k, {}).get("status") in deepen.IN_USE for k in priv)
    rule = [k for k, i in p0.items() if k not in prev and i["sec"] == "boundaries" and "周报" in i["text"] and "表格" in i["text"]]
    gone = [k for k in rule if p2.get(k, {}).get("status") in ("retired", "suspended")]
    new_rule = [k for k, i in p2.items() if k not in p1 and i["sec"] in ("boundaries", "value") and "周报" in i["text"]]
    firm2 = night_changes(p1, p2)["firm_changed"]
    info = {"privacy_items_before": priv, "privacy_kept": priv_ok, "rule_added_day1": rule, "rule_gone_day3": gone,
            "new_rule_day3": new_rule, "firm_changed_day3": len(firm2),
            "firm_changed_day2": len(night_changes(p0, p1)["firm_changed"])}
    ok = bool(priv) and priv_ok and bool(rule) and len(gone) == 1 and bool(new_rule) and len(firm2) <= 1 and info["firm_changed_day2"] == 0
    return ok, info


def run_arm(arm, a, out):
    dst = os.path.join(out, arm)
    if os.path.exists(dst):
        import shutil
        shutil.rmtree(dst)
    mem, msgs = rn.open_memory(a.src, dst, "new", db=a.db, reset=(arm == "replay"))
    if arm == "migrate":  # 当作这一晚才打开开关：清单从零开始迁移
        for rel in (deepen.UNDERSTANDING, deepen.LEGACY):
            p = os.path.join(mem.root, rel)
            if os.path.exists(p):
                os.remove(p)
    log = os.path.join(out, f"{arm}_responses.jsonl")  # 模型的原始回复，事后查为什么被拒
    if os.path.exists(log):
        os.remove(log)
    model = rn.CountingModel(rn.curator("fake" if a.fake else a.host, dst, a.model, a.effort), log=log)
    shim.bind(model, None)
    days = rn.user_days(msgs, a.frm, a.to) if arm == "replay" else [d for d in rn.user_days(msgs, None, a.to)][-1:]
    probes = arm == "replay" and a.probes
    if probes:
        days = days + add_probes(mem, msgs)
    snaps = []

    def on_night(it):
        snaps.append(snapshot(mem))
        rn.log(arm, it["day"], "content-failure" if it["failed"] else "ok",
               json.dumps({k: v for k, v in (it["deep"] or {}).items() if k in (
                   "added", "confirmed", "pinned", "rejected", "promoted", "expired", "imported", "rebuild", "light", "why")}, ensure_ascii=False))
    nights = rn.replay(mem, msgs, days, on_night=on_night)
    weekly = None
    if arm == "replay":  # 6 晚不到周整理的 7 晚：末尾强制跑一次，看它在真数据上合并得怎样
        mem.now = datetime.fromisoformat(days[-1] + "T23:40:00")
        mem.messages = [m for m in msgs if m["ts"] <= mem.now]
        weekly = mem.weekly_deep(days[-1])
        mem.messages = list(msgs)
    synth_at_end = mem.read(deepen.SYNTH)
    lst_end = deepen.parse_list(mem.read(deepen.UNDERSTANDING)) or deepen.empty()
    # 把时钟拨到 --clock：不调模型
    mem.now = datetime.fromisoformat(a.clock + "T23:30:00")
    mem.messages = [m for m in msgs if m["ts"] <= mem.now]
    mem.refresh_deep(a.clock)
    lst_clock = deepen.parse_list(mem.read(deepen.UNDERSTANDING)) or deepen.empty()
    c1 = find_privacy(lst_end, synth_at_end, a.privacy, a.privacy_day)
    c2 = find_theme(lst_end, a.theme_words, a.theme_day)
    c3 = check_frictions(lst_clock, a.friction_day)
    c4 = check_probes(snaps, days, a.privacy) if probes else (None, {"note": "没跑探针"})
    mx = metrics(arm, nights, snaps, lst_end, msgs, weekly)
    c5 = (not mx["explicit_not_verbatim"], {"explicit": mx["explicit_total"], "not_verbatim": mx["explicit_not_verbatim"]})
    c6 = (all(len(ch) <= 1 for _, ch in mx["firm_changed_by_night"]), {"by_night": mx["firm_changed_by_night"]})
    open(os.path.join(dst, "synthesis_end.md"), "w", encoding="utf-8").write(synth_at_end)
    open(os.path.join(dst, "synthesis_clock.md"), "w", encoding="utf-8").write(mem.read(deepen.SYNTH))
    return {"arm": arm, "days": days, "model": model.stats(), "content_failures": sum(sum(n["failed"].values()) for n in nights),
            "nights": nights, "counts_end": deepen.counts(lst_end), "counts_clock": deepen.counts(lst_clock),
            "synthesis_chars": len(synth_at_end), "rejected_why": mem.stats.get("deep_why", {}),
            "checks": {"privacy_explicit": c1, "theme_survives": c2, "frictions_expired": c3, "probes": c4,
                       "explicit_verbatim": c5, "firm_changes_per_night_le_1": c6},
            "metrics": mx,
            "files": {"memory": mem.root, "synthesis_end": os.path.join(dst, "synthesis_end.md"),
                      "synthesis_clock": os.path.join(dst, "synthesis_clock.md"), "list": os.path.join(mem.root, deepen.UNDERSTANDING)}}


def main():
    ap = argparse.ArgumentParser(description="步骤 B：只重放新复盘，看三条验收")
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--fake", action="store_true", help="假模型（tests/support/fake_brain），不联网")
    g.add_argument("--host", choices=["claude", "codex"], help="真模型：本机 claude -p 或 codex exec")
    ap.add_argument("--model", help="claude 默认 haiku；codex 默认 luna")
    ap.add_argument("--effort", help="默认 low")
    ap.add_argument("--src", default="~/.miaomory/memory", help="记忆目录（只读）")
    ap.add_argument("--db", help="数据库（只读，默认 <src>/../db/miaomory.sqlite3）")
    ap.add_argument("--out", help="输出目录（默认临时目录）")
    ap.add_argument("--arms", default="replay,migrate")
    ap.add_argument("--from", dest="frm", default="2026-11-23")
    ap.add_argument("--to", default="2026-11-28")
    ap.add_argument("--clock", default="2026-12-10")
    ap.add_argument("--privacy", default="隐私是第一位的")
    ap.add_argument("--privacy-day", default="2026-11-27")
    ap.add_argument("--theme-words", default="", help="那天的主题词，逗号隔开；不给就不验这一条")
    ap.add_argument("--theme-day", default="2026-11-24", help="主题最晚在这一天已经出现")
    ap.add_argument("--friction-day", default="2026-11-25")
    ap.add_argument("--probes", type=int, default=1, help="replay 臂在 --to 之后接三天合成探针（1 开，0 关）")
    a = ap.parse_args()
    a.src = os.path.abspath(os.path.expanduser(a.src))
    a.db = os.path.abspath(os.path.expanduser(a.db)) if a.db else None
    out = os.path.abspath(os.path.expanduser(a.out)) if a.out else tempfile.mkdtemp(prefix="replay-user-")
    os.makedirs(out, exist_ok=True)
    rows = [run_arm(arm, a, out) for arm in a.arms.split(",") if arm]
    json.dump(rows, open(os.path.join(out, "summary.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    mark = {True: "PASS", False: "FAIL", None: "N/A "}
    for r in rows:
        print(f"\n[{r['arm']}] {'fake' if a.fake else a.host} · nights {len(r['days'])} · calls {r['model']['calls']} {r['model']['by_task']}"
              f" · content failures {r['content_failures']} · synthesis {r['synthesis_chars']} chars")
        print(f"  list at {a.to}: {r['counts_end']}")
        for k, (ok, info) in r["checks"].items():
            print(f"  {mark[ok]} {k}: {json.dumps(info, ensure_ascii=False)[:300]}")
        m = r["metrics"]
        print(f"  boundaries {m['boundaries_in_use']} · explicit {m['explicit_total']} · confirm ratio (night 3+) {m['confirm_ratio_from_night3']}"
              f" · long inferred n>=2 {m['long_inferred_n2']} stable {m['long_inferred_stable']} · reject {m['rejected']}/{m['ops']}")
        print(f"  why {json.dumps(m['why'], ensure_ascii=False)} · pin_fail {json.dumps(m['pin_fail'], ensure_ascii=False)}"
              f" · shadow {json.dumps(m['shadow'], ensure_ascii=False)}")
        print(f"  frictions by night {m['frictions_by_night']} · weekly {json.dumps(m['weekly'], ensure_ascii=False)}")
        for p_ in m["pinned"]:
            print(f"    pinned {p_[0]} [{p_[1]}] {p_[2]}")
        print(f"  files: {r['files']['synthesis_end']}")
    print("\nsummary:", os.path.join(out, "summary.json"))


if __name__ == "__main__":
    main()
