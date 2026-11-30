# -*- coding: utf-8 -*-
"""SKHYNIX 波动高潮闸门完整网格：ST × 窗口 × 阈值，及闸门×出场交互。"""
import os, sys, datetime as dt

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from skhynix_pattern_opt import (load_tf, st_of, run_backtest, score, BASE_EXIT,
                                 EXIT_GRID, IS_FRAC)
from collections import defaultdict

h1 = load_tf("1h")
n = len(h1)
is_end_ts = h1[int(n * IS_FRAC)]["ts"]
print(f"[数据] 1h {n} 根，IS/OOS分界={dt.datetime.utcfromtimestamp(is_end_ts/1000):%Y-%m-%d}，"
      f"闸门窗口自适应上限 = {min(1440, max(200, n//3))}")

ST_LIST = [(8, 4.0), (10, 4.0), (12, 4.0), (15, 4.0), (20, 4.0)]
GATES = [None] + [(w, t) for w in (720, 1369) for t in (0.85, 0.90, 0.95)]


def brief(tr):
    s = score(tr)
    sub_is = [t for t in tr if t["ets"] <= is_end_ts]
    sub_oos = [t for t in tr if t["ets"] > is_end_ts]
    si, so = score(sub_is), score(sub_oos)
    wins = sum(1 for t in tr if t["ret"] > 0)
    eq = peak = 1.0; dd = 0.0
    for t in tr:
        eq *= (1 + t["ret"]); peak = max(peak, eq); dd = max(dd, 1 - eq / peak)
    return si, so, s, wins, dd * 100


rows = []
for p, m in ST_LIST:
    st = st_of(h1, p, m)
    for gate in GATES:
        tr = run_backtest(h1, st, p, BASE_EXIT, gate)
        si, so, s, wins, dd = brief(tr)
        gname = "无闸门        " if gate is None else f"{gate[0]}x{gate[1]:.2f}"
        print(f"ST {p}x{m:g} gate {gname}  IS[{si['n']:2d} {si['total']:+7.1f}%] "
              f"OOS[{so['n']:2d} {so['total']:+7.1f}%] 全={s['total']:+8.1f}% "
              f"PF={s['pf']:.2f} 胜{wins}/{s['n']} dd={dd:.1f}%")
        rows.append((s["total"], so["total"], si["total"], p, m, gate, s["pf"], wins, dd))

rows.sort(key=lambda x: (x[0], x[1]), reverse=True)
print("\n=== 按 全期收益 Top8（含闸门）===")
for tot, o, i, p, m, gate, pf, wins, dd in rows[:8]:
    gname = "无闸门" if gate is None else f"{gate[0]}x{gate[1]:.2f}"
    print(f"  ST {p}x{m:g} gate={gname:<10s} 全={tot:+.1f}% OOS={o:+.1f}% IS={i:+.1f}% "
          f"PF={pf:.2f} 胜{wins} dd={dd:.1f}%")

# 闸门 × 出场交互：全期最高的 3 个（ST, gate）组合再跑出场精调
top3 = []
seen = set()
for tot, o, i, p, m, gate, pf, wins, dd in rows:
    k = (p, gate)
    if k not in seen:
        seen.add(k); top3.append((tot, p, m, gate))
    if len(top3) == 3:
        break

print("\n=== 闸门 × 出场精调（Top3 组合，按 全期 收益 Top3）===")
for tot0, p, m, gate in top3:
    st = st_of(h1, p, m)
    sub = []
    for cfg in EXIT_GRID:
        tr = run_backtest(h1, st, p, cfg, gate)
        si, so, s, wins, dd = brief(tr)
        sub.append((s["total"], so["total"], si["total"], cfg, s["pf"], dd))
    sub.sort(key=lambda x: (x[0], x[1]), reverse=True)
    gname = "无闸门" if gate is None else f"{gate[0]}x{gate[1]:.2f}"
    print(f"\n-- ST {p}x{m:g} gate={gname} --")
    for tot, o, i, cfg, pf, dd in sub[:3]:
        print(f"  TP1 {cfg['tp1_pct']:g}%/{cfg['tp1_ratio']:g}% sl={cfg['sl_mode']}{cfg['sl_pct']:g}% "
              f"全={tot:+.1f}% OOS={o:+.1f}% IS={i:+.1f}% PF={pf:.2f} dd={dd:.1f}%")
