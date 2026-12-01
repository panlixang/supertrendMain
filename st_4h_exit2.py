# -*- coding: utf-8 -*-
"""st_4h_exit2.py — BTC 4h 信号 + TP/SL，反手（reverse）入场语义重算。"""
import os, sys, datetime as dt

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "backend"))
sys.path.insert(0, HERE)

from skhynix_pattern_opt import st_of, simulate, score
from st_4h_exit import load_1h, agg4h, yearly

IS_END = dt.datetime(2025, 1, 22, tzinfo=dt.UTC).timestamp() * 1000


def run_reverse(bars, st, cfg):
    """反手语义：每次翻转平旧仓（含止损/TP1 提前出场），同一翻转收盘反手开新仓。"""
    flips = sorted(st["flips"], key=lambda f: f["i"])
    n = len(bars)
    trades = []
    pending = None
    for f in flips:
        i = f["i"]
        if i is None or i >= n or i < 50:
            continue
        if pending:
            exit_i = max(i, pending[1] + 1)
            r, _, _ = simulate(pending[0], pending[1], exit_i, bars, st, cfg)
            trades.append(dict(side=pending[0], ret=r, ets=bars[pending[1]]["ts"]))
        pending = (f["type"], i)
    if pending:
        r, _, _ = simulate(pending[0], pending[1], n - 1, bars, st, cfg)
        trades.append(dict(side=pending[0], ret=r, ets=bars[pending[1]]["ts"]))
    return trades


def main():
    bars = agg4h(load_1h())
    print(f"4h 根数 {len(bars)}  IS/OOS 分界 2025-01-22  语义=翻转即反手")
    results = []
    for p, m in ((11, 6.0), (15, 6.0), (10, 6.0), (12, 6.0)):
        st = st_of(bars, p, m)
        pure_cfg = dict(tp1_pct=1e9, tp1_ratio=0.0, sl_pct=1e9, sl_mode="pct",
                        move_sl_to_entry=False, trail_with_st=False)
        tr = run_reverse(bars, st, pure_cfg)
        results.append((score(tr)["total"], p, m, "纯翻转(无TP/SL)", "无", False, tr))
        for tp in (2.0, 3.0, 5.0, 8.0):
            for ratio in (30.0, 50.0, 70.0):
                for sl_mode, slp in (("st", 0.0), ("pct", 2.0), ("pct", 3.0), ("pct", 5.0)):
                    for trail in (False, True):
                        cfg = dict(tp1_pct=tp, tp1_ratio=ratio, sl_pct=slp, sl_mode=sl_mode,
                                   move_sl_to_entry=True, trail_with_st=trail)
                        tr2 = run_reverse(bars, st, cfg)
                        sl_txt = "st" if sl_mode == "st" else f"pct{slp:g}"
                        results.append((score(tr2)["total"], p, m,
                                        f"TP1 {tp:g}%/{ratio:g}%", sl_txt, trail, tr2))
    results.sort(key=lambda r: r[0], reverse=True)
    print("\nTop 15：")
    print(f"{'ST':>7s} {'出场':<18s} {'止损':>7s} {'跟踪':>4s} {'全样本':>9s} {'dd':>6s} {'IS':>9s} {'OOS':>9s} {'n':>4s} {'PF':>6s}")
    for tot, p, m, exit_txt, sl_txt, trail, tr in results[:15]:
        s = score(tr)
        s_is = score([t for t in tr if t["ets"] <= IS_END])
        s_oos = score([t for t in tr if t["ets"] > IS_END])
        print(f"{p}x{m:g}  {exit_txt:<18s} {sl_txt:>7s} {'开' if trail else '关':>4s} "
              f"{tot:>+8.1f}% {s['dd']:>5.1f}% {s_is['total']:>+8.1f}% {s_oos['total']:>+8.1f}% "
              f"{s['n']:>4d} {s['pf']:>6.2f}")

    print("\n纯翻转基线：")
    for tot, p, m, exit_txt, sl_txt, trail, tr in results:
        if exit_txt.startswith("纯翻转"):
            s = score(tr)
            s_is = score([t for t in tr if t["ets"] <= IS_END])
            s_oos = score([t for t in tr if t["ets"] > IS_END])
            print(f"{p}x{m:g}  {tot:>+8.1f}% dd{s['dd']:.1f}% IS{s_is['total']:+.1f}% OOS{s_oos['total']:+.1f}% n={s['n']} PF={s['pf']:.2f}")

    print("\nTop 3 分年：")
    for tot, p, m, exit_txt, sl_txt, trail, tr in results[:3]:
        yy = yearly(tr)
        print(f"  {p}x{m:g} {exit_txt} sl={sl_txt} trail={'开' if trail else '关'} 全{tot:+.1f}%: "
              + " ".join(f"{y}:{(v-1)*100:+.1f}%" for y, v in sorted(yy.items())))

    print("\ndd<=25% 且 OOS>0 且 n>=30 Top 10：")
    ok = []
    for tot, p, m, exit_txt, sl_txt, trail, tr in results:
        if exit_txt.startswith("纯翻转"):
            continue
        s = score(tr)
        s_oos = score([t for t in tr if t["ets"] > IS_END])
        if s["dd"] <= 25.0 and s_oos["total"] > 0 and s["n"] >= 30:
            ok.append((tot, p, m, exit_txt, sl_txt, trail, tr, s, s_oos))
    for tot, p, m, exit_txt, sl_txt, trail, tr, s, s_oos in ok[:10]:
        s_is = score([t for t in tr if t["ets"] <= IS_END])
        print(f"{p}x{m:g}  {exit_txt:<18s} {sl_txt:>7s} {'开' if trail else '关':>4s} "
              f"{tot:>+8.1f}% {s['dd']:>5.1f}% {s_is['total']:>+8.1f}% {s_oos['total']:>+8.1f}% "
              f"{s['n']:>4d} {s['pf']:>6.2f}")
    if not ok:
        print("  （无）")


if __name__ == "__main__":
    main()
