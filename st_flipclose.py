# -*- coding: utf-8 -*-
"""st_flipclose.py — 「翻转即平旧仓 + 符合条件开新仓」语义的正确复刻（独立只读脚本）。

用户确认的线上引擎语义（2026-12-01）：
  每次 ST 翻转：无条件平掉旧仓（含 TP1/止损提前出场，剩余部分以翻转根收盘平）；
  开新仓需通过闸门（atr_pctile_gate）等条件，通过则同一翻转根收盘反手开仓。

对比对象：run_backtest 旧口径（平仓后不重开，等下一次翻转才开——等价于每次回测
  只做一个方向）。用 43 线上配置基线量化两口径差异。

用法: py st_flipclose.py
"""
import os, sys, json, datetime as dt

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "backend"))
sys.path.insert(0, HERE)

from skhynix_pattern_opt import st_of, simulate, pct_rank_cached, score
from st_multi import load_sym  # noqa: E402

IS_FRAC = 0.70

# (sym, tf, p, m, gate, tp1, ratio, sl_mode, sl_pct, trail) —— 43 线上配置
LIVE43 = [
    ("NVDA",  "30m", 20, 6.0, (240, 0.85),  2.0, 50.0, "st",  2.0, True),
    ("AMD",   "30m", 20, 6.0, (240, 0.85),  1.5, 50.0, "st",  2.0, True),
    ("BTC",   "1h",  11, 6.0, (1440, 0.90), 2.0, 30.0, "st",  2.4, False),
    ("MU",    "1h",  20, 5.0, (1440, 0.95), 2.0, 50.0, "st",  2.0, True),
    ("SPCX",  "1h",  10, 5.0, (240, 0.90),  2.5, 50.0, "st",  2.0, True),
    ("ETH",   "1h",  12, 4.0, None,         1.5, 20.0, "pct", 10.0, False),
    ("CL",    "1h",  10, 6.0, (240, 0.85),  2.0, 50.0, "pct", 1.5, True),
    ("TSLA",  "30m", 8,  6.0, (480, 0.90),  3.0, 50.0, "pct", 3.0, True),
    ("INTC",  "30m", 12, 6.0, (480, 0.95),  3.0, 50.0, "pct", 1.5, True),
    ("SNDK",  "30m", 12, 4.0, (240, 0.90),  2.0, 50.0, "pct", 3.0, True),
    ("AVGO",  "30m", 8,  4.0, (240, 0.90),  3.0, 70.0, "pct", 3.0, True),
    ("GOOGL", "1h",  12, 5.0, None,         2.5, 70.0, "pct", 1.0, True),
]


def run_flipclose(bars, st, p, cfg, gate):
    """正确语义：每次翻转无条件平旧仓；开新仓须过闸门，通过则同根收盘反手。"""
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
            trades.append(dict(side=pending[0], ret=r, ets=bars[pending[1]]["ts"]))
            pending = None
        if gate and pct_rank[i] is not None and pct_rank[i] >= gate[1]:
            continue          # 平了旧仓但不符合开仓条件 → 空仓
        pending = (f["type"], i)
    if pending:
        r, _, _ = simulate(pending[0], pending[1], n - 1, bars, st, cfg)
        trades.append(dict(side=pending[0], ret=r, ets=bars[pending[1]]["ts"]))
    return trades


def run_old(bars, st, p, cfg, gate):
    """旧口径（run_backtest）：翻转平旧仓后 continue，下一次翻转才重开。"""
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
            trades.append(dict(side=pending[0], ret=r, ets=bars[pending[1]]["ts"]))
            pending = None
            continue
        if gate and pct_rank[i] is not None and pct_rank[i] >= gate[1]:
            continue
        pending = (f["type"], i)
    if pending:
        r, _, _ = simulate(pending[0], pending[1], n - 1, bars, st, cfg)
        trades.append(dict(side=pending[0], ret=r, ets=bars[pending[1]]["ts"]))
    return trades


def sides(trades):
    longs = sum(1 for t in trades if t["side"] == "buy")
    return f"{longs}多/{len(trades)-longs}空"


def main():
    print(f"{'品种':<6s} {'周期':<4s} {'旧口径(单方向)':>26s} {'新口径(平旧+条件开新)':>26s} {'方向分布 新':>12s}")
    print(f"{'':6s} {'':4s} {'全/OOS/n/dd':>26s} {'全/OOS/n/dd':>26s}")
    for sym, tf, p, m, gate, tp1, ratio, slm, slp, trail in LIVE43:
        bars = load_sym(sym, tf)
        n = len(bars)
        is_end = bars[int(n * IS_FRAC)]["ts"]
        st = st_of(bars, p, m)
        cfg = dict(tp1_pct=tp1, tp1_ratio=ratio, sl_pct=slp, sl_mode=slm,
                   move_sl_to_entry=True, trail_with_st=trail)
        old = run_old(bars, st, p, cfg, gate)
        new = run_flipclose(bars, st, p, cfg, gate)
        so, sn = score(old), score(new)
        oo = score([t for t in old if t["ets"] > is_end])
        on = score([t for t in new if t["ets"] > is_end])
        print(f"{sym:<6s} {tf:<4s} {so['total']:>+10.1f}/{oo['total']:>+7.1f}% n{so['n']:>3d} dd{so['dd']:>4.1f} "
              f"{sn['total']:>+10.1f}/{on['total']:>+7.1f}% n{sn['n']:>3d} dd{sn['dd']:>4.1f} {sides(new):>12s}")


if __name__ == "__main__":
    main()
