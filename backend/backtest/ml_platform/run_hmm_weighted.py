# -*- coding: utf-8 -*-
"""P4b：HMM 降权化验证 —— 不拦截，改减仓。

背景（实验 #4 结论）：HMM p_fav 硬拦截 PF 改善 +7.6% 但收益增量 -80%，
说明 favorable 概率是【信号质量信息】而非【开关】。本实验把它接入仓位维度。

规则（先验固定，不在验证段调参）：
    w_i = 0.5   if p_fav(i) < 0.5   （对齐引擎 trade_half 语义：保证金减半）
    w_i = 1.0   otherwise
复利口径（与引擎 sizing=equity 一致）：权益 = Π(1 + w_i·r_i)，
    r_i 为该信号按线上出场口径的整笔收益率（标签，含手续费）。

对照三臂：baseline(w≡1) / weighted(HMM 减半) / blocked(p_fav≥0.5 才开仓)。
评估：purged WF 逐折逐品种复利，折 0 无训练段跳过（三臂同口径）。

晋级门槛（三条同时满足）：
  1) weighted 汇总 OOS 收益 > baseline
  2) weighted 汇总最大回撤 ≤ baseline
  3) 品种级稳定：weighted 收益 ≥ baseline 的品种 ≥ 2/3
用法：
  py backend/backtest/ml_platform/run_hmm_weighted.py --syms all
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

import numpy as np                                     # noqa: E402

import ml_features as mf                               # noqa: E402
import eval_protocol as ep                             # noqa: E402
import experiments as ex                               # noqa: E402
import regime_hmm                                      # noqa: E402
import run_regime_compare as rc                        # noqa: E402

REPORT_DIR = os.path.join(HERE, "reports")
WEIGHT_LOW = 0.5        # 先验固定：p_fav<0.5 → 半仓
THR = 0.5               # 先验固定：favorable 概率阈值


def path_metrics(rs: list[float], ws: list[float]) -> dict:
    """逐笔加权复利路径的最终收益与最大回撤。"""
    eq, peak, max_dd = 1.0, 1.0, 0.0
    for r, w in zip(rs, ws):
        eq *= (1.0 + w * r)
        peak = max(peak, eq)
        if peak > 0:
            max_dd = max(max_dd, (peak - eq) / peak)
    return {"total_ret_pct": round((eq - 1.0) * 100, 2),
            "max_dd_pct": round(max_dd * 100, 2), "n": len(rs)}


def run_weighted(samples: list[dict], sym_candles: dict, n_folds: int = 6):
    """逐折给样本算 p_fav 与三臂权重，返回 (per_symbol, aggregate, fold_rows)。"""
    folds = ep.purged_folds(samples, n_folds)
    variants = ("baseline", "weighted", "blocked")
    weights = {v: {} for v in variants}          # id(smp) -> w，按品种分链复利
    fold_rows = []
    for k, fd in enumerate(folds):
        tr, va = fd["train"], fd["valid"]
        if len(tr) < 50 or len(va) < 10:
            continue
        for sym, candles in sym_candles.items():
            r = np.log(np.array([c["c"] for c in candles]))
            tr_idx = [s["i"] for s in tr if s["sym"] == sym]
            sym_va = [s for s in va if s["sym"] == sym]
            if not tr_idx or not sym_va:
                for smp in sym_va:
                    for v in variants:
                        weights[v][id(smp)] = (0.0 if v == "blocked" else 1.0)
                continue
            p_fav = regime_hmm.favorable_prob(r[: max(tr_idx) + 1], r, thr=THR)
            for smp in sym_va:
                fav = bool(p_fav[smp["i"]])
                weights["baseline"][id(smp)] = 1.0
                weights["weighted"][id(smp)] = 1.0 if fav else WEIGHT_LOW
                weights["blocked"][id(smp)] = 1.0 if fav else 0.0
        fold_rows.append({"fold": k, "n_valid": len(va)})
    # 逐品种把（折间时间连续的）OOS 样本串成一条复利路径
    per_symbol = {}
    for sym in sym_candles:
        ss = sorted((s for s in samples if s["sym"] == sym and id(s) in weights["baseline"]),
                    key=lambda s: s["ts"])
        if len(ss) < 5:
            continue
        rs = [s["pnl_pct"] / 100.0 for s in ss]
        row = {"n": len(ss)}
        for v in variants:
            row[v] = path_metrics(rs, [weights[v][id(s)] for s in ss])
        per_symbol[sym] = row
    agg = {}
    for v in variants:
        tot = sum(per_symbol[s][v]["total_ret_pct"] for s in per_symbol)
        # 汇总回撤：品种等权平均近似（各品种独立保证金）
        agg[v] = {"total_ret_pct": round(tot, 2),
                  "avg_dd_pct": round(float(np.mean(
                      [per_symbol[s][v]["max_dd_pct"] for s in per_symbol])), 2),
                  "n_symbols": len(per_symbol)}
    return per_symbol, agg, fold_rows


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
    ap.add_argument("--fee", type=float, default=0.0005)
    args = ap.parse_args()
    exit_cfg = {"tp1_pct": args.tp1, "tp1_ratio": args.tp1_ratio,
                "sl_mode": args.sl_mode, "sl_pct": args.sl_pct,
                "trail_with_st": bool(args.trail)}

    print(f"[1/3] 构建池化数据集（ST {args.periods}×{args.mult}）...")
    samples, sym_candles, per_sym_stats = rc.build_pool(args, exit_cfg)
    print(f"  合计 {len(samples)} 样本")

    print(f"[2/3] purged walk-forward：{args.folds} 折，三臂对照 "
          f"(baseline / HMM半仓 w={WEIGHT_LOW} / 硬拦截) ...")
    per_symbol, agg, fold_rows = run_weighted(samples, sym_candles, args.folds)

    print("[3/3] 判定并注册 ...")
    checks = {
        "ret_beats_baseline": agg["weighted"]["total_ret_pct"]
        > agg["baseline"]["total_ret_pct"],
        "dd_not_worse": agg["weighted"]["avg_dd_pct"]
        <= agg["baseline"]["avg_dd_pct"],
        "symbol_stability": sum(
            1 for s in per_symbol.values()
            if s["weighted"]["total_ret_pct"] >= s["baseline"]["total_ret_pct"])
        >= (len(per_symbol) * 2 + 2) // 3,
    }
    passed = all(checks.values())
    n_hist = len(ex.list_experiments(10000))
    exp_id = ex.register_experiment(
        model="hmm_weighted", symbol="+".join(sym_candles), tf=args.tf,
        data_file="pooled", st_periods=args.periods, st_multiplier=args.mult,
        label_cfg={**exit_cfg, "hmm_thr": THR, "weight_low": WEIGHT_LOW},
        feature_set="regime-filters", n_samples=len(samples),
        n_win=sum(s["label"] for s in samples))
    ex.add_result(exp_id, -1, 0, len(samples), None,
                  {"per_symbol": per_symbol, "aggregate": agg,
                   "checks": checks})
    ex.set_decision(exp_id, "wf_pass" if passed else "wf_fail",
                    f"ret {agg['weighted']['total_ret_pct']}% vs 基线 "
                    f"{agg['baseline']['total_ret_pct']}%")

    os.makedirs(REPORT_DIR, exist_ok=True)
    report_path = os.path.join(
        REPORT_DIR, f"hmm_weighted_{args.tf}_{time.strftime('%Y%m%d_%H%M%S')}.json")
    with open(report_path, "w", encoding="utf-8") as f:
        json.dump({"experiment_id": exp_id, "per_symbol_stats": per_sym_stats,
                   "per_symbol": per_symbol, "aggregate": agg,
                   "checks": checks, "fold_rows": fold_rows,
                   "rule": {"thr": THR, "weight_low": WEIGHT_LOW},
                   "generated_at": time.strftime("%Y-%m-%d %H:%M:%S")},
                  f, ensure_ascii=False, indent=1)

    print()
    print("=" * 64)
    print(f"实验 #{exp_id}  HMM 降权三臂对照（OOS 复利，品种等权汇总）")
    print("=" * 64)
    for v, label in (("baseline", "基线(全仓)"), ("weighted", "HMM半仓"),
                     ("blocked", "硬拦截")):
        a = agg[v]
        print(f"  {label:<10} OOS收益={a['total_ret_pct']:>9.2f}%"
              f"  平均回撤={a['avg_dd_pct']:>6.2f}%  ({a['n_symbols']} 品种)")
    print("-" * 64)
    for sym, row in per_symbol.items():
        print(f"  {sym:<8} 基线 {row['baseline']['total_ret_pct']:>8.2f}%"
              f" / DD {row['baseline']['max_dd_pct']:>5.1f}%"
              f"  半仓 {row['weighted']['total_ret_pct']:>8.2f}%"
              f" / DD {row['weighted']['max_dd_pct']:>5.1f}%"
              f"  硬拦 {row['blocked']['total_ret_pct']:>8.2f}%")
    print("-" * 64)
    for k, v in checks.items():
        print(f"  {'✅' if v else '❌'} {k}")
    state = "通过（wf_pass）" if passed else "未通过（wf_fail）"
    print(f"\n  判定: {state}")
    print(f"  报告: {report_path}")
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
