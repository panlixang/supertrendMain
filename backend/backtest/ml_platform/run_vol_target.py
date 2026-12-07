# -*- coding: utf-8 -*-
"""G2：波动率目标化仓位（候选 4）—— 不改信号，改杠杆。

假设：ST 系统的收益来源是趋势跟随的结构性溢价，信号本身无增量可预测；
但【仓位大小】与波动率的关系可以优化——波动率高时降杠杆、低时升杠杆，
目标是让每笔风险敞口相对恒定（波动率目标化，业界标准风控技术）。

规则（先验固定，不在验证段调参）：
    w_i = clip(med_atr_train(sym) / atr_pct_i, 0.5, 1.5)
    med_atr_train = 该品种训练段样本的 ATR% 中位数（因果锚点，逐折重估）
    atr_pct_i     = 信号根 ATR(11×6)/close×100
复利口径同试验 #5：权益 = Π(1 + w_i·r_i)，逐品种串联折间路径。

三臂：baseline(w≡1) / vol_target(w 如上式) / inv_vol 极端版(w=clip(...,0.25,2.0))
晋级门槛：
  1) vol_target 汇总收益 > baseline
  2) vol_target 平均回撤 ≤ baseline
  3) 品种稳定：vol_target 收益 ≥ baseline 的品种 ≥ 2/3

定位：这是【执行层/组合层】改造，与已证伪的预测层实验正交。
用法：
  py backend/backtest/ml_platform/run_vol_target.py --syms all --tf 1H
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.normpath(os.path.join(HERE, "..", "..")))

import numpy as np                                    # noqa: E402

import eval_protocol as ep                            # noqa: E402
import experiments as ex                              # noqa: E402
import run_regime_compare as rc                       # noqa: E402
from indicators import super_trend                    # noqa: E402
from run_hmm_weighted import path_metrics             # noqa: E402

REPORT_DIR = os.path.join(HERE, "reports")
W_LO, W_HI = 0.5, 1.5          # 标准档：最多半仓到 1.5 倍
INV_LO, INV_HI = 0.25, 2.0     # 极端档
DER_LO, DER_HI = 0.5, 1.0      # 只降不升（不放大杠杆，与实盘仓位约束一致）
MIN_TRAIN_ATR = 10             # 锚点中位数最少样本数


def atr_pct_series(candles: list[dict], st_periods: int, st_mult: float) -> list[float]:
    st = super_trend([c["o"] for c in candles], [c["h"] for c in candles],
                     [c["l"] for c in candles], [c["c"] for c in candles],
                     periods=st_periods, multiplier=st_mult, change_atr=True)
    atr = st["atr"]
    return [(atr[i] / candles[i]["c"] * 100.0)
            if (atr[i] and candles[i]["c"]) else 0.0
            for i in range(len(candles))]


def run_arms(samples: list[dict], atr_pct: dict, n_folds: int = 6):
    folds = ep.purged_folds(samples, n_folds)
    arms = ("baseline", "vol_target", "inv_vol", "derisk")
    weights = {a: {} for a in arms}
    for fd in folds:
        tr, va = fd["train"], fd["valid"]
        if len(tr) < 50 or len(va) < 10:
            continue
        for sym in atr_pct:
            tr_a = [atr_pct[sym][s["i"]] for s in tr
                    if s["sym"] == sym and atr_pct[sym][s["i"]] > 0]
            for smp in va:
                if smp["sym"] != sym:
                    continue
                a_i = atr_pct[sym][smp["i"]]
                weights["baseline"][id(smp)] = 1.0
                if len(tr_a) >= MIN_TRAIN_ATR and a_i > 0:
                    med = float(np.median(tr_a))
                    weights["vol_target"][id(smp)] = float(
                        np.clip(med / a_i, W_LO, W_HI))
                    weights["inv_vol"][id(smp)] = float(
                        np.clip(med / a_i, INV_LO, INV_HI))
                    weights["derisk"][id(smp)] = float(
                        np.clip(med / a_i, DER_LO, DER_HI))
                else:
                    for a in arms[1:]:
                        weights[a][id(smp)] = 1.0
    per_symbol = {}
    for sym in atr_pct:
        ss = sorted((s for s in samples
                     if s["sym"] == sym and id(s) in weights["baseline"]),
                    key=lambda s: s["ts"])
        if len(ss) < 5:
            continue
        rs = [s["pnl_pct"] / 100.0 for s in ss]
        row = {"n": len(ss)}
        for a in arms:
            row[a] = path_metrics(rs, [weights[a][id(s)] for s in ss])
            row[a]["avg_w"] = round(
                float(np.mean([weights[a][id(s)] for s in ss])), 3)
        per_symbol[sym] = row
    agg = {}
    for a in arms:
        agg[a] = {"total_ret_pct": round(
            sum(per_symbol[s][a]["total_ret_pct"] for s in per_symbol), 2),
            "avg_dd_pct": round(float(np.mean(
                [per_symbol[s][a]["max_dd_pct"] for s in per_symbol])), 2),
            "n_symbols": len(per_symbol)}
    return per_symbol, agg


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--syms", default="all")
    ap.add_argument("--tf", default="1H", choices=list(rc.BAR_MS))
    ap.add_argument("--periods", type=int, default=11)
    ap.add_argument("--mult", type=float, default=6.0)
    ap.add_argument("--tp1", type=float, default=2.0)
    ap.add_argument("--tp1-ratio", type=float, default=30.0)
    ap.add_argument("--sl-mode", default="st", choices=["st", "pct"])
    ap.add_argument("--sl-pct", type=float, default=2.0)
    ap.add_argument("--trail", type=int, default=0)
    ap.add_argument("--folds", type=int, default=6)
    ap.add_argument("--rule", default="derisk",
                    choices=["vol_target", "derisk", "inv_vol"],
                    help="挑战者臂（先验规则选择，默认只降不升 derisk）")
    ap.add_argument("--fee", type=float, default=0.0005)
    args = ap.parse_args()
    exit_cfg = {"tp1_pct": args.tp1, "tp1_ratio": args.tp1_ratio,
                "sl_mode": args.sl_mode, "sl_pct": args.sl_pct,
                "trail_with_st": bool(args.trail)}

    print(f"[1/3] 构建池化数据集（ST {args.periods}×{args.mult}）...")
    samples, sym_candles, per_sym_stats = rc.build_pool(args, exit_cfg)
    print(f"  合计 {len(samples)} 样本")
    print("[2/3] 计算各品种 ATR% 序列 + 三臂权重 ...")
    atr_pct = {sym: atr_pct_series(cs, args.periods, args.mult)
               for sym, cs in sym_candles.items()}
    per_symbol, agg = run_arms(samples, atr_pct, args.folds)

    ch = args.rule
    checks = {
        "ret_beats_baseline": agg[ch]["total_ret_pct"]
        > agg["baseline"]["total_ret_pct"],
        "dd_not_worse": agg[ch]["avg_dd_pct"]
        <= agg["baseline"]["avg_dd_pct"],
        "symbol_stability": sum(
            1 for s in per_symbol.values()
            if s[ch]["total_ret_pct"] >= s["baseline"]["total_ret_pct"])
        >= (len(per_symbol) * 2 + 2) // 3,
    }
    passed = all(checks.values())
    print("[3/3] 判定并注册 ...")
    exp_id = ex.register_experiment(
        model=f"vol_target:{ch}", symbol="+".join(sym_candles), tf=args.tf,
        data_file="pooled", st_periods=args.periods, st_multiplier=args.mult,
        label_cfg={**exit_cfg, "w_range": [W_LO, W_HI],
                   "inv_range": [INV_LO, INV_HI],
                   "derisk_range": [DER_LO, DER_HI], "rule": ch},
        feature_set="execution-vol-target", n_samples=len(samples),
        n_win=sum(s["label"] for s in samples))
    ex.add_result(exp_id, -1, 0, len(samples), None,
                  {"per_symbol": per_symbol, "aggregate": agg,
                   "checks": checks})
    ex.set_decision(exp_id, "wf_pass" if passed else "wf_fail",
                    f"{ch} {agg[ch]['total_ret_pct']}% vs 基线 "
                    f"{agg['baseline']['total_ret_pct']}%")

    os.makedirs(REPORT_DIR, exist_ok=True)
    report_path = os.path.join(
        REPORT_DIR, f"vol_target_{args.tf}_{time.strftime('%Y%m%d_%H%M%S')}.json")
    with open(report_path, "w", encoding="utf-8") as f:
        json.dump({"experiment_id": exp_id, "per_symbol_stats": per_sym_stats,
                   "per_symbol": per_symbol, "aggregate": agg, "checks": checks,
                   "rule": {"w_range": [W_LO, W_HI],
                            "inv_range": [INV_LO, INV_HI]},
                   "generated_at": time.strftime("%Y-%m-%d %H:%M:%S")},
                  f, ensure_ascii=False, indent=1)

    print()
    print("=" * 64)
    print(f"实验 #{exp_id}  波动率目标化对照（OOS 复利，品种等权汇总，挑战者={ch}）")
    print("=" * 64)
    for a, label in (("baseline", "基线(固定仓位)"), ("vol_target", "波动率目标 0.5~1.5"),
                     ("derisk", "只降不升 0.5~1.0"), ("inv_vol", "极端版 0.25~2.0")):
        g = agg[a]
        print(f"  {label:<20} OOS收益={g['total_ret_pct']:>9.2f}%"
              f"  平均回撤={g['avg_dd_pct']:>6.2f}%  ({g['n_symbols']} 品种)")
    print("-" * 64)
    for sym, row in per_symbol.items():
        print(f"  {sym:<8} 基线 {row['baseline']['total_ret_pct']:>8.2f}%"
              f" / DD {row['baseline']['max_dd_pct']:>5.1f}%"
              f"  挑战 {row[ch]['total_ret_pct']:>8.2f}%"
              f" / DD {row[ch]['max_dd_pct']:>5.1f}%"
              f"  均仓 {row[ch]['avg_w']}")
    print("-" * 64)
    for k, v in checks.items():
        print(f"  {'✅' if v else '❌'} {k}")
    state = "通过（wf_pass）" if passed else "未通过（wf_fail）"
    print(f"\n  判定: {state}")
    print(f"  报告: {report_path}")
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
