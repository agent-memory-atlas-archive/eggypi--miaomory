"""把 run_codex_eval.py 的结果和之前的成绩放在一起比（同一批题，回答和判分都是 GLM 5.3，只有后台整理的模型不同）。

用法：python3 evals/compare.py evals/out_luna_low
对照：中文用第 12 轮 12a（后台 GLM 5.3，三次的平均）；英文用全部 500 道那次（后台 GLM 5.3 Flash）。
价格按公开的 API 价折算（gpt-6-luna 每百万词元：输入 0.10、缓存输入 0.01、输出 0.50 美元），只作参考：
在 Codex 里用的是订阅额度，不按这个价扣钱。
"""
import collections
import glob
import json
import os
import sys

EVAL = os.path.expanduser(os.environ.get("MIAOMORY_LME_DIR", "~/longmemeval_s"))  # LongMemEval-S 评测代码和数据所在的目录
ok = lambda r: r.get("correct") in (True, "True", "true", 1)
P_IN, P_CACHED, P_OUT = 0.10 / 1e6, 0.01 / 1e6, 0.50 / 1e6


def load(pattern):
    out = {}
    for f in glob.glob(pattern):
        try:
            r = json.load(open(f, encoding="utf-8"))
        except Exception:
            continue
        if isinstance(r, dict) and "qid" in r:
            out[r["qid"]] = r
    return out


def main(d):
    new = load(os.path.join(d, "*.json"))
    zh_runs = [load(os.path.join(EVAL, "results", "opt_r12a_zh", f"r12a_{i}", "zh11_*.json")) for i in (1, 2, 3)]
    en_base = load(os.path.join(EVAL, "work_full500", "out_*", "opt", "*.json"))
    zh = sorted(q for q in new if q.startswith("zh11_"))
    en = sorted(q for q in new if not q.startswith("zh11_"))
    print(f"结果 {len(new)} 道（中文 {len(zh)}、英文 {len(en)}）")

    def zh_block(qs, title):
        if not qs:
            return
        n = sum(ok(new[q]) for q in qs)
        base = [sum(ok(r[q]) for q in qs if q in r) for r in zh_runs]
        print(f"  {title}：Luna 对 {n}/{len(qs)} = {n / len(qs):.1%}；之前（GLM 5.3 整理）三次各对 {base}，平均 {sum(base) / 3 / len(qs):.1%}")
    print("\n== 中文合成题")
    zh_block(zh, "全部")
    zh_block([q for q in zh if not q.endswith("_abs")], "不含拒答")
    zh_block([q for q in zh if q.endswith("_abs")], "拒答题")
    by = collections.defaultdict(list)
    for q in zh:
        by[new[q]["type"]].append(q)
    for t, qs in sorted(by.items()):
        zh_block(qs, t)
    worse = [q for q in zh if not ok(new[q]) and sum(ok(r[q]) for r in zh_runs if q in r) >= 2]
    better = [q for q in zh if ok(new[q]) and sum(ok(r[q]) for r in zh_runs if q in r) <= 1]
    print(f"  之前三次至少对两次、这次错的：{worse}")
    print(f"  之前三次至多对一次、这次对的：{better}")

    print("\n== 英文 LongMemEval-S")
    if en:
        n = sum(ok(new[q]) for q in en)
        b = sum(ok(en_base[q]) for q in en if q in en_base)
        print(f"  Luna 对 {n}/{len(en)} = {n / len(en):.1%}；同一批题在全部 500 道那次（GLM 5.3 Flash 整理）对 {b}/{len(en)} = {b / len(en):.1%}")
        for q in en:
            print(f"    {q:<16} {new[q]['type']:<26} Luna {'对' if ok(new[q]) else '错'}  之前 {'对' if q in en_base and ok(en_base[q]) else '错'}")

    print("\n== 后台整理（每份记忆）")
    stats = {os.path.basename(f)[:-5]: json.load(open(f, encoding="utf-8")) for f in glob.glob(os.path.join(d, "_stats", "*.json"))}
    tot = collections.Counter()
    for k, s in sorted(stats.items()):
        for x in ("codex_calls", "input_tokens", "cached_input_tokens", "output_tokens", "claims_considered", "claims_rejected", "unorganized_lines", "codex_seconds"):
            tot[x] += s.get(x, 0)
        cost = (s["input_tokens"] - s["cached_input_tokens"]) * P_IN + s["cached_input_tokens"] * P_CACHED + s["output_tokens"] * P_OUT
        print(f"  {k:<16} 调用 {s['codex_calls']:>4} 次，输入 {s['input_tokens'] / 1e4:6.1f} 万（缓存 {s['cached_input_tokens'] / 1e4:5.1f} 万），输出 {s['output_tokens'] / 1e4:5.2f} 万，"
              f"写入 {s.get('write_minutes', 0)} 分钟，原话核对被拒 {s['claims_rejected']}/{s['claims_considered']}，未整理 {s['unorganized_lines']} 行，约 ${cost:.3f}")
    if stats:
        n = len(stats)
        cost = (tot["input_tokens"] - tot["cached_input_tokens"]) * P_IN + tot["cached_input_tokens"] * P_CACHED + tot["output_tokens"] * P_OUT
        print(f"  合计 {n} 份记忆：调用 {tot['codex_calls']} 次，每次平均输入 {tot['input_tokens'] / max(1, tot['codex_calls']):.0f} 词元、"
              f"平均耗时 {tot['codex_seconds'] / max(1, tot['codex_calls']):.1f} 秒；原话核对被拒 {tot['claims_rejected']}/{tot['claims_considered']} = "
              f"{tot['claims_rejected'] / max(1, tot['claims_considered']):.1%}；未整理 {tot['unorganized_lines']} 行；按 API 价约 ${cost:.2f}（每份 ${cost / n:.3f}）")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "evals/out_luna_low")
