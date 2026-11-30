# -*- coding: utf-8 -*-
"""SNDK 完整2026数据上复测旧配置 vs 新配置（1h）。"""
import os, sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import sndk_pattern_opt as S
from skhynix_pattern_opt import st_of, run_backtest, score


def rep(label, p, m, gate, cfg):
    st = st_of(bars, p, m)
    tr = run_backtest(bars, st, p, cfg, gate)
    si = score([t for t in tr if t["ets"] <= is_end])
    so = score([t for t in tr if t["ets"] > is_end])
    s = score(tr)
    wins = sum(1 for t in tr if t["ret"] > 0)
    eq = peak = 1.0; dd = 0.0
    for t in tr:
        eq *= (1 + t["ret"]); peak = max(peak, eq); dd = max(dd, 1 - eq / peak)
    print(f"{label}: 全={s['total']:+.1f}% n={s['n']} 胜{wins}/{s['n']} "
          f"PF={s['pf']:.2f} dd={dd*100:.1f}% | IS={si['total']:+.1f}% "
          f"OOS={so['total']:+.1f}% OOSn={so['n']}")


if __name__ == "__main__":
    bars = S.load_tf("1h")
    n = len(bars)
    is_end = bars[int(n * 0.70)]["ts"]
    print(f"1h {n} 根")
    A = dict(tp1_pct=2.0, tp1_ratio=70.0, sl_pct=2.0, sl_mode="st",
             move_sl_to_entry=True, trail_with_st=True)
    B = dict(tp1_pct=2.0, tp1_ratio=50.0, sl_pct=2.0, sl_mode="st",
             move_sl_to_entry=True, trail_with_st=True)
    C = dict(tp1_pct=1.5, tp1_ratio=50.0, sl_pct=2.0, sl_mode="st",
             move_sl_to_entry=True, trail_with_st=True)
    rep("旧: ST15x2 gate2160x0.85 TP1 2%/70%", 15, 2.0, (2160, 0.85), A)
    rep("旧: ST15x2 gate2160x0.85 TP1 2%/50%", 15, 2.0, (2160, 0.85), B)
    rep("旧: ST15x2 无闸门 TP1 2%/50%", 15, 2.0, None, B)
    rep("新: ST8x6 gate120x0.90 TP1 1.5%/50%", 8, 6.0, (120, 0.90), C)
    rep("新: ST10x6 无闸门 TP1 2%/70%", 10, 6.0, None, A)
