# -*- coding: utf-8 -*-
"""SNDK 1h 旧配置 vs 新配置同口径对比：ST15x2+gate2160x0.85+TP1 2% vs ST20x3 无闸门 TP1 2%/50%。"""
import os, sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import sndk_pattern_opt as S
from skhynix_pattern_opt import st_of, run_backtest, score


def report(label, p, m, gate, cfg):
    st = st_of(bars, p, m)
    tr = run_backtest(bars, st, p, cfg, gate)
    sub_is = [t for t in tr if t["ets"] <= is_end_ts]
    sub_oos = [t for t in tr if t["ets"] > is_end_ts]
    si, so, s = score(sub_is), score(sub_oos), score(tr)
    wins = sum(1 for t in tr if t["ret"] > 0)
    eq = peak = 1.0; dd = 0.0
    for t in tr:
        eq *= (1 + t["ret"]); peak = max(peak, eq); dd = max(dd, 1 - eq / peak)
    reasons = {}
    for t in tr:
        reasons[t["reason"]] = reasons.get(t["reason"], 0) + 1
    pf_oos = so["pf"]
    ok = pf_oos > 1 and si["total"] > 0 and so["n"] >= 8 and s["n"] >= 15 and dd <= 0.15
    print(f"{label}  [{'PASS' if ok else '未过'}]")
    print(f"  全: n={s['n']} 总收益={s['total']:+.1f}% PF={s['pf']:.2f} "
          f"胜={wins}/{s['n']}({wins/max(s['n'],1)*100:.0f}%) dd={dd*100:.1f}%")
    print(f"  IS: n={si['n']} {si['total']:+.1f}%   OOS: n={so['n']} {so['total']:+.1f}% PF={pf_oos:.2f}")
    print(f"  出场分布: {reasons}")
    return s["total"], so["total"]


if __name__ == "__main__":
    bars = S.load_tf("1h")          # DB 已有数据，离线加载 + 11-19 断崖复权
    n = len(bars)
    is_end_ts = bars[int(n * 0.70)]["ts"]
    cap = min(2160, max(200, n // 3))
    print(f"1h {n} 根  IS/OOS 分界(ts)={is_end_ts}  闸门窗口 2160 将被裁剪为 {cap}")

    A = dict(tp1_pct=2.0, tp1_ratio=70.0, sl_pct=2.0, sl_mode="st",
             move_sl_to_entry=True, trail_with_st=True)
    A50 = dict(A, tp1_ratio=50.0)
    B = dict(tp1_pct=2.0, tp1_ratio=50.0, sl_pct=2.0, sl_mode="st",
             move_sl_to_entry=True, trail_with_st=True)

    print("\n== A: 旧配置 ST 15x2 + gate 2160x0.85 + TP1 2%/70% + sl=st2% ==")
    report("A(2%/70%)", 15, 2.0, (2160, 0.85), A)
    report("A(2%/50%)", 15, 2.0, (2160, 0.85), A50)

    print("\n== B: 新配置 ST 20x3 无闸门 + TP1 2%/50% + sl=st2% ==")
    report("B", 20, 3.0, None, B)

    print("\n== 补充: 旧 ST15x2 无闸门 / ST15x3 无闸门（看 ST 差异还是闸门差异）==")
    report("ST15x2 无闸门", 15, 2.0, None, B)
    report("ST15x3 无闸门", 15, 3.0, None, B)
    report("ST20x3 gate2160x0.85", 20, 3.0, (2160, 0.85), B)
