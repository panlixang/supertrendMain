# -*- coding: utf-8 -*-
"""st_audit_sl.py — 43/47 线上配置初始止损审计（独立只读脚本，不改现有代码）。

口径：形态识别页单档出场引擎（skhynix_pattern_opt.simulate，已与线上逐笔一致验证）。
审计对象：每笔真实入场点（ST 翻转 + 波动高潮闸门过滤后）的初始止损距离
  sl_mode=st  → 初始止损=持仓方向 ST 线（配置里的 sl_pct 为死字段，不生效）
  sl_mode=pct → 固定百分比硬止损（距离恒定）
统计：距离中位/P90/最大、距离>TP1 占比（初始盈亏比倒挂）、最差单笔已实现亏损、
      初始止损全额触发时的 ROE 冲击 = 最大距离 × 杠杆。

用法: py st_audit_sl.py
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

# (sym, tf, p, m, gate, tp1, ratio, sl_mode, sl_pct, trail_with_st, 杠杆)
# 43 线上配置，2026-12-01 回读 /api/pattern/trade/config 逐字段核对一致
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

# 47 服务器 A/B 档（2026-11-30 起）
AB47 = [
    ("NVDA", "1h",  12, 4.0, (480, 0.85), 2.0, 50.0, "st",  2.0, True, 10),
    ("MU",   "30m", 12, 5.0, (480, 0.85), 1.5, 50.0, "st",  2.0, True, 10),
    ("SNDK", "15m", 20, 6.0, (960, 0.90), 2.0, 50.0, "st",  2.0, True, 10),
    ("INTC", "15m", 12, 4.0, (480, 0.85), 3.0, 50.0, "st",  2.0, True, 10),
    ("TSLA", "1h",  12, 3.0, (480, 0.90), 3.0, 50.0, "pct", 1.5, True, 10),
    ("AMD",  "1h",  12, 4.0, (720, 0.95), 3.0, 50.0, "st",  2.0, True, 10),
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


def iter_trades(bars, st, p, cfg, gate):
    """复刻 run_backtest 循环，逐笔返回 (entry_i, side, ret)。"""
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
            trades.append((pending[1], pending[0], r))
            pending = None
            continue
        if gate and pct_rank[i] is not None and pct_rank[i] >= gate[1]:
            continue
        pending = (f["type"], i)
    if pending:
        r, _, _ = simulate(pending[0], pending[1], n - 1, bars, st, cfg)
        trades.append((pending[1], pending[0], r))
    return trades


def pctile(sorted_v, q):
    return sorted_v[min(int(len(sorted_v) * q), len(sorted_v) - 1)]


def audit(rows, title):
    print("\n" + "=" * 104)
    print(title)
    print("=" * 104)
    print(f"{'品种':<6s} {'周期':<4s} {'止损':<12s} {'TP1':>4s} {'笔数':>4s} "
          f"{'中位':>7s} {'P90':>7s} {'最大':>7s} {'>TP1':>6s} {'最差单笔':>9s} {'止损ROE@杠杆':>13s}")
    for sym, tf, p, m, gate, tp1, ratio, slm, slp, trail, lev in rows:
        bars = load_sym(sym, tf)
        st = st_of(bars, p, m)
        cfg = dict(tp1_pct=tp1, tp1_ratio=ratio, sl_pct=slp, sl_mode=slm,
                   move_sl_to_entry=True, trail_with_st=trail)
        up, dn = st["up"], st["dn"]
        dists, rets = [], []
        for entry_i, side, ret in iter_trades(bars, st, p, cfg, gate):
            long = side == "buy"
            entry = bars[entry_i]["c"]
            line = (up if long else dn)[entry_i]
            dists.append(abs(entry - line) / entry * 100 if slm == "st" and line else slp)
            rets.append(ret)
        ds = sorted(dists)
        med, p90, mx = pctile(ds, .5), pctile(ds, .9), ds[-1]
        over = sum(1 for d in dists if d > tp1) / len(dists) * 100
        worst = min(rets) * 100
        sl_txt = f"st (死字段{slp:g}%)" if slm == "st" else f"pct {slp:g}% 固定"
        print(f"{sym:<6s} {tf:<4s} {sl_txt:<12s} {tp1:>4.1f} {len(ds):>4d} "
              f"{med:>6.2f}% {p90:>6.2f}% {mx:>6.2f}% {over:>5.1f}% {worst:>8.1f}% {mx * lev:>12.0f}%")


if __name__ == "__main__":
    audit(LIVE43, "43 服务器线上配置 — 初始止损距离审计（本地数据同口径复现）")
    audit(AB47, "47 服务器 A/B 档 — 初始止损距离审计")
