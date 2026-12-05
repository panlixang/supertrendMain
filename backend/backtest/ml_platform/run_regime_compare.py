# -*- coding: utf-8 -*-
"""P4 regime 对照实验：基线 vs 现有 ER 闸门 vs 线上打分制 vs HMM。

同一批样本（池化 meta-labeling 数据集，标签=线上口径整笔盈亏）上比较
四种「放行/拦截」规则，全部走 purged walk-forward：

  baseline   全部信号放行（现行无闸门口径）
  er_gate    regime.classify(ER20, 0.15).tradable（引擎原生 ER 闸门）
  score60    regime_scoring.score_signal 总分 ≥ 60（线上打分制门槛）
  hmm        2 状态高斯 HMM，EM 只拟合训练段收益，p_fav ≥ 0.5 放行

HMM 的方法学要点：参数只在训练段拟合，验证段前向滤波因果输出。
阈值 0.5 先验固定，不在验证段调。

判定（HMM 晋级需同时满足）：
  1) HMM 增量收益 > 0
  2) HMM 增量收益 > ER 闸门增量（挑战者必须赢现任）
  3) 折间稳定 ≥ 2/3
用法：
  py backend/backtest/ml_platform/run_regime_compare.py --syms all
"""
from __future__ import annotations

import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.normpath(os.path.join(HERE, "..", "..")))

import ml_features as mf                        # noqa: E402
import eval_protocol as ep                      # noqa: E402
import experiments as ex                        # noqa: E402
import regime_hmm                               # noqa: E402

from indicators import super_trend, st_signals  # noqa: E402
from regime import TradeConfig, efficiency_ratio, classify  # noqa: E402
from strategy import mtf_bias, grade            # noqa: E402
from regime_scoring import score_signal         # noqa: E402

import numpy as np                              # noqa: E402

BAR_MS = {"15m": 15 * 60_000, "30m": 30 * 60_000, "1H": 3600_000}
REPORT_DIR = os.path.join(HERE, "reports")
SCORE_MIN = 60.0          # 线上打分制放行门槛（run_backtest 默认 min_total_score）


def build_pool(args, exit_cfg):
    """池化数据集 + 每样本附 er_gate / score60 两个静态过滤判定。"""
    syms = (mf.SYMS_1H if args.syms == "all"
            else [s.strip().upper() for s in args.syms.split(",")])
    per_sym_stats, sym_candles = [], {}
    samples = []
    for k, sym in enumerate(syms):
        try:
            path, candles = mf.load_candles(sym, args.tf)
            ds_k = mf.build_dataset(candles, args.periods, args.mult,
                                    exit_cfg, fee_rate=args.fee,
                                    sym_id=len(sym_candles))
        except (FileNotFoundError, ValueError) as e:
            print(f"  跳过 {sym}: {e}")
            continue
        # 每个翻转根的 ER / 打分判定（与引擎 eval_open_gate 同口径）
        st = super_trend([c["o"] for c in candles], [c["h"] for c in candles],
                         [c["l"] for c in candles], [c["c"] for c in candles],
                         periods=args.periods, multiplier=args.mult,
                         change_atr=True)
        sigs = {s["ts"]: s for s in st_signals(candles, st, args.tf)}
        cfg = TradeConfig(enabled=True)
        p = {"periods": args.periods, "multiplier": args.mult}
        n = len(candles)
        for smp in ds_k["samples"]:
            i = smp["i"]
            prefix = candles[: i + 1]
            er = efficiency_ratio(prefix)
            smp["er_gate"] = bool(classify(er, cfg.er_min).get("tradable"))
            sc = 0.0
            sig = sigs.get(smp["ts"])
            if sig:
                try:
                    verdict = mtf_bias({args.tf: prefix}, p)["verdict"]
                except Exception:
                    verdict = "mixed"
                sig["grade"] = grade(sig, verdict)
                try:
                    sc = score_signal(sig, prefix, cfg,
                                      candles_by_tf={args.tf: prefix},
                                      p=p)["total_score"]
                except Exception:
                    sc = 0.0
            smp["score60"] = bool(sc >= SCORE_MIN)
            smp["sym"] = sym
            samples.append(smp)
        sym_candles[sym] = candles
        ls_k = ds_k["label_stats"]
        per_sym_stats.append({"symbol": sym, "n": ls_k["n"],
                              "win": ls_k["win"],
                              "ret_sum_pct": ls_k["ret_sum_pct"]})
        print(f"  {sym}: {ls_k['n']} 样本（胜率 "
              f"{ls_k['win'] / ls_k['n'] * 100:.1f}%）")
    return samples, sym_candles, per_sym_stats


def run_compare(samples: list[dict], sym_candles: dict, n_folds: int = 6):
    """逐折比较四种规则。返回 (fold_rows, aggregate)。"""
    folds = ep.purged_folds(samples, n_folds)
    filters = ("er_gate", "score60", "hmm")
    fold_rows = []
    pooled = {f: [] for f in ("base",) + filters}
    for k, fd in enumerate(folds):
        tr, va = fd["train"], fd["valid"]
        if len(tr) < 50 or len(va) < 10:
            continue
        # HMM：逐品种在训练段收益上拟合，全序列前向滤波（因果）
        # 默认放行（该折训练段无此品种样本时无拟合，退回基线）
        for smp in va:
            smp["hmm"] = True
        for sym, candles in sym_candles.items():
            r = np.log(np.array([c["c"] for c in candles]))
            tr_idx = [s["i"] for s in tr if s["sym"] == sym]
            if not tr_idx:
                continue
            p_fav = regime_hmm.favorable_prob(r[: max(tr_idx) + 1], r, thr=0.5)
            for smp in va:
                if smp["sym"] == sym:
                    smp["hmm"] = bool(p_fav[smp["i"]])
        row = {"fold": k, "n_valid": len(va)}
        rets = [s["pnl_pct"] / 100.0 for s in va]
        labels = [s["label"] for s in va]
        row["base"] = ep.metrics_at_idx(list(range(len(va))), labels, rets)
        for f in filters:
            keep = [j for j, s in enumerate(va) if s[f]]
            row[f] = ep.metrics_at_idx(keep, labels, rets)
            row[f]["delta_ret"] = round(row[f]["ret_sum_pct"]
                                        - row["base"]["ret_sum_pct"], 2)
        fold_rows.append(row)
        pooled["base"] += va
        for f in filters:
            pooled[f] += [s for s in va if s[f]]
    agg = {}
    for name in ("base",) + filters:
        ss = pooled[name]
        rets = [s["pnl_pct"] / 100.0 for s in ss]
        agg[name] = ep.metrics_at_idx(list(range(len(ss))),
                                      [s["label"] for s in ss], rets)
        agg[name]["n_valid_total"] = len(ss)
    return fold_rows, agg


def main() -> int:
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--syms", default="all")
    ap.add_argument("--tf", default="1H", choices=list(BAR_MS))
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
    samples, sym_candles, per_sym_stats = build_pool(args, exit_cfg)
    if len(samples) < 100:
        print("样本不足，中止")
        return 2
    print(f"  合计 {len(samples)} 样本")

    print(f"[2/3] purged walk-forward：{args.folds} 折，四种规则对照 ...")
    fold_rows, agg = run_compare(samples, sym_candles, args.folds)

    print("[3/3] 判定并注册 ...")
    n_hist = len(ex.list_experiments(10000))
    thr_pf = ep.tightening(n_hist + 1)
    d_hmm = agg["hmm"]["ret_sum_pct"] - agg["base"]["ret_sum_pct"]
    d_er = agg["er_gate"]["ret_sum_pct"] - agg["base"]["ret_sum_pct"]
    d_sc = agg["score60"]["ret_sum_pct"] - agg["base"]["ret_sum_pct"]
    n_pos = sum(1 for r in fold_rows if r["hmm"]["delta_ret"] > 0)
    checks = {
        "hmm_delta_positive": d_hmm > 0,
        "hmm_beats_er": d_hmm > d_er,
        "fold_stability": n_pos >= (len(fold_rows) * 2 + 2) // 3,
    }
    passed = all(checks.values())

    os.makedirs(REPORT_DIR, exist_ok=True)
    report_path = os.path.join(
        REPORT_DIR, f"regime_compare_{args.tf}_{time.strftime('%Y%m%d_%H%M%S')}.json")
    exp_id = ex.register_experiment(
        model="hmm_filter", symbol="+".join(sym_candles), tf=args.tf,
        data_file="pooled", st_periods=args.periods, st_multiplier=args.mult,
        label_cfg={**exit_cfg, "hmm_thr": 0.5, "score_min": SCORE_MIN},
        feature_set="regime-filters", n_samples=len(samples),
        n_win=sum(s["label"] for s in samples))
    ex.add_result(exp_id, -1, 0, len(samples), None, {"fold_rows": fold_rows,
                                                      "aggregate": agg,
                                                      "verdict": checks})
    ex.set_decision(exp_id, "wf_pass" if passed else "wf_fail",
                    f"HMM delta={d_hmm:+.2f}% vs ER {d_er:+.2f}% vs 打分 {d_sc:+.2f}%"
                    f" 稳定 {n_pos}/{len(fold_rows)} 折")
    report = {"experiment_id": exp_id, "per_symbol_stats": per_sym_stats,
              "fold_rows": fold_rows, "aggregate": agg,
              "checks": checks, "deltas": {"hmm": d_hmm, "er": d_er,
                                           "score60": d_sc},
              "generated_at": time.strftime("%Y-%m-%d %H:%M:%S")}
    with open(report_path, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=1)

    print()
    print("=" * 64)
    print(f"实验 #{exp_id}  regime 对照（purged WF {args.folds} 折样本外汇总）")
    print("=" * 64)
    for name, label in (("base", "基线(全部)"), ("er_gate", "ER 闸门"),
                        ("score60", "打分制≥60"), ("hmm", "HMM p≥0.5")):
        m = agg[name]
        d = (m["ret_sum_pct"] - agg["base"]["ret_sum_pct"]) if name != "base" else 0.0
        print(f"  {label:<12} n={m['n']:>4}  ret_sum={m['ret_sum_pct']:>8.2f}%"
              f"  PF={m['pf']}  delta={d:+.2f}%")
    print("-" * 64)
    for r in fold_rows:
        print(f"  折{r['fold']}: ER {r['er_gate']['delta_ret']:+7.2f}%"
              f"  打分 {r['score60']['delta_ret']:+7.2f}%"
              f"  HMM {r['hmm']['delta_ret']:+7.2f}%")
    print("-" * 64)
    for k, v in checks.items():
        print(f"  {'✅' if v else '❌'} {k}")
    state = "通过（wf_pass）" if passed else "未通过（wf_fail）"
    print(f"\n  判定: {state}")
    print(f"  报告: {report_path}")
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
