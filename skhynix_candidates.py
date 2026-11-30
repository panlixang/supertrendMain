# -*- coding: utf-8 -*-
"""四个候选配置 + 20x4 上的出场精调补充，逐月明细对比。复用 skhynix_pattern_opt 的口径。"""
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
fmt = lambda ts: dt.datetime.utcfromtimestamp(ts / 1000).strftime("%Y-%m-%d")
is_end_ts = h1[int(n * IS_FRAC)]["ts"]

CANDS = [
    ("A 20x4  TP1 2%/70%  sl=st2%", 20, 4.0, BASE_EXIT),
    ("B 8x4   TP1 2.5%/50% sl=st2%", 8, 4.0,
     dict(tp1_pct=2.5, tp1_ratio=50.0, sl_pct=2.0, sl_mode="st",
          move_sl_to_entry=True, trail_with_st=True)),
    ("C 8x4   TP1 3%/50%   sl=pct2%", 8, 4.0,
     dict(tp1_pct=3.0, tp1_ratio=50.0, sl_pct=2.0, sl_mode="pct",
          move_sl_to_entry=True, trail_with_st=True)),
    ("D 8x4   TP1 2.5%/50% sl=pct2%", 8, 4.0,
     dict(tp1_pct=2.5, tp1_ratio=50.0, sl_pct=2.0, sl_mode="pct",
          move_sl_to_entry=True, trail_with_st=True)),
]


def monthly(tr):
    m = defaultdict(float)
    for t in tr:
        key = dt.datetime.utcfromtimestamp(t["ets"] / 1000).strftime("%Y-%m")
        m[key] = m[key] * (1 + t["ret"]) if key in m else 1 + t["ret"]
    return m


def show(label, tr):
    s = score(tr)
    mi, mo = [], []
    for t in tr:
        tgt = mi if t["ets"] <= is_end_ts else mo
        tgt.append(t["ret"])
    eq = peak = 1.0; dd = 0.0; cons = 0; max_cons = 0
    for t in tr:
        eq *= (1 + t["ret"]); peak = max(peak, eq); dd = max(dd, 1 - eq / peak)
        cons = cons + 1 if t["ret"] <= 0 else 0
        max_cons = max(max_cons, cons)
    wins = sum(1 for r in [t["ret"] for t in tr] if r > 0)
    reasons = defaultdict(int)
    for t in tr:
        reasons[t["reason"]] += 1
    print(f"\n--- {label} ---")
    print(f"  全期: n={s['n']} 总={s['total']:+.1f}% PF={s['pf']:.2f} 胜率={wins}/{s['n']}"
          f"({wins/s['n']*100:.0f}%) dd={dd*100:.1f}% 最长连亏={max_cons}")
    print(f"  退出分布: {dict(reasons)}")
    for name, sub in (("IS", mi), ("OOS", mo)):
        e = 1.0
        for r in sub:
            e *= 1 + r
        w = sum(1 for r in sub if r > 0)
        print(f"  {name}: n={len(sub):2d} 总={(e-1)*100:+8.1f}%  胜 {w}/{len(sub)}")
    mm = monthly(tr)
    print("  逐月: " + "  ".join(f"{k}={v*100-100:+6.1f}%" for k, v in sorted(mm.items())))


print(f"[数据] 1h {n} 根 {fmt(h1[0]['ts'])} ~ {fmt(h1[-1]['ts'])}  IS/OOS分界={fmt(is_end_ts)}")

for label, p, m, cfg in CANDS:
    st = st_of(h1, p, m)
    show(label, run_backtest(h1, st, p, cfg, None))

print("\n=== 补充: 20x4 上的出场精调（按 OOS Top5）===")
st = st_of(h1, 20, 4.0)
res = []
for cfg in EXIT_GRID:
    tr = run_backtest(h1, st, 20, cfg, None)
    s_is, _ = None, None
    sub_is = [t for t in tr if t["ets"] <= is_end_ts]
    sub_oos = [t for t in tr if t["ets"] > is_end_ts]
    ei = (1 + score(sub_is)["total"] / 100) if sub_is else 1.0
    eo = (1 + score(sub_oos)["total"] / 100) if sub_oos else 1.0
    res.append(((eo - 1) * 100, (ei - 1) * 100, cfg, score(tr)))
res.sort(key=lambda x: (x[0], x[1]), reverse=True)
for o, i, cfg, s in res[:5]:
    print(f"  TP1 {cfg['tp1_pct']:g}%/{cfg['tp1_ratio']:g}% sl={cfg['sl_mode']}{cfg['sl_pct']:g}% "
          f"OOS={o:+.1f}% IS={i:+.1f}% 全={s['total']:+.1f}% PF={s['pf']:.2f}")
