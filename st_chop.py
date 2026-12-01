# -*- coding: utf-8 -*-
"""st_chop.py — 验证「高倍 ST 在震荡段是死亡路」并测试 ER 震荡闸门（独立只读脚本）。

口径：43 线上配置（形态页引擎同口径，与 st_audit_sl.py 相同），单变量原则：
  信号/出场/杠杆全不动，只改入场条件（加 ER 闸门）。

两步：
  A) 分桶：每笔入场按入场时 ER(20)（Kaufman 效率比 = 净位移/路径长度）分桶，
     看亏损是否集中在低 ER（震荡）桶 —— 验证用户命题。
  B) 闸门：er < t 不开仓，t ∈ (0.10~0.30)，看每品种 Δ收益/IS/OOS 双向一致性。

ER 定义与线上 range_gate 的 ER20 同源（net位移 / sum|Δc|），0=纯震荡 1=单边直行。
用法: py st_chop.py
"""
import os, sys, json

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "backend"))
sys.path.insert(0, HERE)

from skhynix_pattern_opt import st_of, simulate, pct_rank_cached

DATA_DIR = os.path.join(HERE, "backend", "backtest", "data")
IS_FRAC = 0.70

# (sym, tf, p, m, gate, tp1, ratio, sl_mode, sl_pct, trail, lev) —— 43 线上配置
LIVE43 = [
    ("NVDA",  "30m", 20, 6.0, (240, 0.85),  2.0, 50.0, "st",  2.0, True,  10),
    ("AMD",   "30m", 20, 6.0, (240, 0.85),  1.5, 50.0, "st",  2.0, True,  10),
    ("BTC",   "1h",  11, 6.0, (1440, 0.90), 2.0, 30.0, "st",  2.4, False, 10),
    ("MU",    "1h",  20, 5.0, (1440, 0.95), 2.0, 50.0, "st",  2.0, True,  10),
    ("SPCX",  "1h",  10, 5.0, (240, 0.90),  2.5, 50.0, "st",  2.0, True,  8),
    ("ETH",   "1h",  12, 4.0, None,         1.5, 20.0, "pct", 10.0, False, 10),
    ("CL",    "1h",  10, 6.0, (240, 0.85),  2.0, 50.0, "pct", 1.5, True,  10),
    ("TSLA",  "30m", 8,  6.0, (480, 0.90),  3.0, 50.0, "pct", 3.0, True,  10),
    ("INTC",  "30m", 12, 6.0, (480, 0.95),  3.0, 50.0, "pct", 1.5, True,  10),
    ("SNDK",  "30m", 12, 4.0, (240, 0.90),  2.0, 50.0, "pct", 3.0, True,  10),
    ("AVGO",  "30m", 8,  4.0, (240, 0.90),  3.0, 70.0, "pct", 3.0, True,  8),
    ("GOOGL", "1h",  12, 5.0, None,         2.5, 70.0, "pct", 1.0, True,  8),
]


def load_sym(sym, tf):
    path = os.path.join(DATA_DIR, f"{sym}_2026_{tf}.json")
    if not os.path.exists(path):
        path = os.path.join(DATA_DIR, f"{sym}_2025_2026_{tf}.json")
    with open(path, encoding="utf-8") as f:
        raw = json.load(f)
    bars = [dict(ts=int(b["ts"]), o=float(b["o"]), h=float(b["h"]),
                 l=float(b["l"]), c=float(b["c"])) for b in raw]
    bars.sort(key=lambda b: b["ts"])
    for i in range(1, len(bars)):
        r = bars[i]["c"] / bars[i - 1]["c"]
        if abs(r - 1) > 0.5:
            fac = r
            for b in bars[:i]:
                b["o"] *= fac; b["h"] *= fac; b["l"] *= fac; b["c"] *= fac
            break
    return bars


def er_series(closes, n=20):
    """Kaufman ER：|c[i]-c[i-n]| / sum|Δc|，含信号根。"""
    out = [None] * len(closes)
    for i in range(n, len(closes)):
        net = abs(closes[i] - closes[i - n])
        path = sum(abs(closes[j] - closes[j - 1]) for j in range(i - n + 1, i + 1))
        out[i] = net / path if path > 0 else 0.0
    return out


def run(bars, st, p, cfg, gate, ers, er_min):
    """gate=ATR分位闸门(可None)，er_min=ER闸门(可None)。复刻 run_backtest 循环。"""
    flips = sorted(st["flips"], key=lambda f: f["i"])
    n = len(bars)
    pct_rank = None
    if gate:
        window, _thr = gate
        window = min(window, max(200, n // 3))
        pct_rank = pct_rank_cached(bars, p, window)
    trades = []
    pending = None
    for f in flips:
        i = f["i"]
        if i is None or i >= n or i < 50:
            continue
        if pending:
            exit_i = max(i, pending[1] + 1)
            r, _, _ = simulate(pending[0], pending[1], exit_i, bars, st, cfg)
            trades.append(dict(i=pending[1], side=pending[0], ret=r,
                               er=ers[pending[1]], ts=bars[pending[1]]["ts"]))
            pending = None
            continue
        if gate and pct_rank[i] is not None and pct_rank[i] >= gate[1]:
            continue
        if er_min is not None and (ers[i] is None or ers[i] < er_min):
            continue
        pending = (f["type"], i)
    if pending:
        r, _, _ = simulate(pending[0], pending[1], n - 1, bars, st, cfg)
        trades.append(dict(i=pending[1], side=pending[0], ret=r,
                           er=ers[pending[1]], ts=bars[pending[1]]["ts"]))
    return trades


def score(trades):
    eq = peak = 1.0; dd = 0.0
    for t in trades:
        eq *= (1 + t["ret"]); peak = max(peak, eq); dd = max(dd, 1 - eq / peak)
    return (eq - 1) * 100, dd * 100


def main():
    BUCKETS = ((0.0, 0.10), (0.10, 0.20), (0.20, 0.30), (0.30, 0.50), (0.50, 2.0))
    print("=" * 100)
    print("A) 43 线上配置：入场时 ER(20) 分桶收益（验证「震荡=死亡路」）")
    print("=" * 100)
    print(f"{'品种':<6s} " + " ".join(f"{f'{lo:.1f}-{hi:.1f}':>16s}" for lo, hi in BUCKETS))
    agg = {b: [] for b in BUCKETS}
    for sym, tf, p, m, gate, tp1, ratio, slm, slp, trail, lev in LIVE43:
        bars = load_sym(sym, tf)
        st = st_of(bars, p, m)
        cfg = dict(tp1_pct=tp1, tp1_ratio=ratio, sl_pct=slp, sl_mode=slm,
                   move_sl_to_entry=True, trail_with_st=trail)
        ers = er_series([b["c"] for b in bars], 20)
        tr = run(bars, st, p, cfg, gate, ers, None)
        cells = []
        for lo, hi in BUCKETS:
            sub = [t["ret"] * 100 for t in tr if t["er"] is not None and lo <= t["er"] < hi]
            if sub:
                avg = sum(sub) / len(sub); tot = sum(sub)
                cells.append(f"n{len(sub):<3d} 均{avg:+6.1f}% 和{tot:+7.1f}%")
                agg[(lo, hi)].append((len(sub), tot))
            else:
                cells.append(f"{'—':>16s}")
        print(f"{sym:<6s} " + " ".join(f"{c:>16s}" for c in cells))

    print("\n低 ER 桶汇总（品种和收益的中位）：")
    for lo, hi in BUCKETS:
        v = sorted(t for _, t in agg[(lo, hi)]) if agg[(lo, hi)] else []
        n_tr = sum(n for n, _ in agg[(lo, hi)])
        med = v[len(v) // 2] if v else 0.0
        neg = sum(1 for _, t in agg[(lo, hi)] if t < 0)
        tot_syms = len(agg[(lo, hi)])
        print(f"  ER {lo:.2f}-{hi:.2f}: {n_tr:>4d} 笔  品种和收益中位 {med:+7.1f}%  亏损品种 {neg}/{tot_syms}")

    # ---- B) ER 闸门 ----
    print("\n" + "=" * 100)
    print("B) ER 闸门测试（其余全部不动，仅 er<阈值 不开仓；IS/OOS=70/30）")
    print("=" * 100)
    print(f"{'品种':<6s} {'基线全/OOS':>16s} " +
          " ".join(f"{'t=' + f'{t:.2f}':>14s}" for t in (0.10, 0.15, 0.20, 0.25, 0.30)))
    summary = {t: [] for t in (0.10, 0.15, 0.20, 0.25, 0.30)}
    for sym, tf, p, m, gate, tp1, ratio, slm, slp, trail, lev in LIVE43:
        bars = load_sym(sym, tf)
        n = len(bars)
        is_end = bars[int(n * IS_FRAC)]["ts"]
        st = st_of(bars, p, m)
        cfg = dict(tp1_pct=tp1, tp1_ratio=ratio, sl_pct=slp, sl_mode=slm,
                   move_sl_to_entry=True, trail_with_st=trail)
        ers = er_series([b["c"] for b in bars], 20)
        base = run(bars, st, p, cfg, gate, ers, None)
        b_tot, _ = score(base)
        b_oos, _ = score([t for t in base if t["ts"] > is_end])
        row = f"{sym:<6s} {b_tot:>+7.1f}/{b_oos:>+6.1f}"
        for t in (0.10, 0.15, 0.20, 0.25, 0.30):
            g = run(bars, st, p, cfg, gate, ers, t)
            tot, _ = score(g)
            oos, _ = score([x for x in g if x["ts"] > is_end])
            isv, _ = score([x for x in g if x["ts"] <= is_end])
            both = "↗" if (tot > b_tot and oos > b_oos) else ("↘" if (tot < b_tot and oos < b_oos) else " ")
            row += f" {tot:>+7.1f}/{oos:>+6.1f}{both}"
            summary[t].append((tot - b_tot, oos - b_oos, isv, sym))
        print(row)

    print("\n闸门汇总（Δ全/ΔOOS 中位，及双向改善品种数）：")
    for t, rows in summary.items():
        d_all = sorted(r[0] for r in rows)
        d_oos = sorted(r[1] for r in rows)
        both_up = sum(1 for a, o, _, _ in rows if a > 0 and o > 0)
        both_dn = sum(1 for a, o, _, _ in rows if a < 0 and o < 0)
        print(f"  t={t:.2f}: Δ全中位 {d_all[len(d_all)//2]:+7.1f}%  ΔOOS中位 {d_oos[len(d_oos)//2]:+7.1f}%  "
              f"双升 {both_up}/12  双降 {both_dn}/12")


if __name__ == "__main__":
    main()
