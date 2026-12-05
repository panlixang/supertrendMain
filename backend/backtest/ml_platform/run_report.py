# -*- coding: utf-8 -*-
"""P1 首轮报告入口：数据 → 数据集 → purged walk-forward → 判定 → 注册。

用法（工作目录任意）：
  py backend/backtest/ml_platform/run_report.py                 # BTC 1h 默认口径
  py backend/backtest/ml_platform/run_report.py --sym ETH --tf 1H
  py backend/backtest/ml_platform/run_report.py --periods 11 --mult 6.0 \
      --tp1 2.0 --tp1-ratio 30 --trail 0                        # 覆盖口径
  py backend/backtest/ml_platform/run_report.py --folds 6 --embargo 24

输出：
  1) 控制台汇总表（基线 vs AI，逐折 + 汇总 + 四条门槛判定）
  2) reports/{SYM}_{TF}_{时间戳}.json 完整报告
  3) experiments.db 注册（experiment + 各折 results + decision）
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "model_pool"))

import ml_features as mf                 # noqa: E402
import eval_protocol as ep               # noqa: E402
import experiments as ex                 # noqa: E402
import model_pool.lgbm_meta as lgbm      # noqa: E402

try:
    import model_pool.catboost_meta as catb   # noqa: E402
except ImportError:
    catb = None
try:
    import model_pool.xgb_meta as xgbc        # noqa: E402
except ImportError:
    xgbc = None

MODEL_POOL = {"lgbm_meta": lgbm}
if catb:
    MODEL_POOL["catboost_meta"] = catb
if xgbc:
    MODEL_POOL["xgb_meta"] = xgbc
BAR_MS = {"15m": 15 * 60_000, "30m": 30 * 60_000, "1H": 3600_000,
          "4h": 4 * 3600_000, "1d": 24 * 3600_000}
REPORT_DIR = os.path.join(HERE, "reports")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sym", default="BTC",
                    help="单品种模式（与 --syms 二选一，同时给时 --syms 优先）")
    ap.add_argument("--syms", default=None,
                    help="池化模式：逗号分隔品种，如 BTC,ETH,AMD 或 all")
    ap.add_argument("--tf", default="1H", choices=list(BAR_MS))
    ap.add_argument("--periods", type=int, default=11)
    ap.add_argument("--mult", type=float, default=6.0)
    ap.add_argument("--tp1", type=float, default=2.0)
    ap.add_argument("--tp1-ratio", type=float, default=30.0)
    ap.add_argument("--sl-mode", default="st", choices=["st", "pct"])
    ap.add_argument("--sl-pct", type=float, default=2.0)
    ap.add_argument("--trail", type=int, default=0)
    ap.add_argument("--folds", type=int, default=6)
    ap.add_argument("--embargo", type=int, default=0)
    ap.add_argument("--min-frac", type=float, default=0.3)
    ap.add_argument("--model", default="lgbm_meta", choices=list(MODEL_POOL))
    ap.add_argument("--ctx", action="store_true",
                    help="启用跨品种上下文特征（BTC/ETH 领先者状态+相对强弱+4h 趋势）")
    ap.add_argument("--fee", type=float, default=0.0005)
    args = ap.parse_args()
    exit_cfg = {"tp1_pct": args.tp1, "tp1_ratio": args.tp1_ratio,
                "sl_mode": args.sl_mode, "sl_pct": args.sl_pct,
                "trail_with_st": bool(args.trail)}

    # 领先者数据（--ctx 时一次性载入，全部品种共用）
    leaders = None
    if args.ctx:
        leaders = {}
        for lsym in mf.LEADERS:
            try:
                leaders[lsym] = mf.load_candles(lsym, args.tf)[1]
                print(f"  领先者 {lsym}: {len(leaders[lsym])} 根")
            except FileNotFoundError as e:
                print(f"  领先者 {lsym} 缺数据，对应特征将为 NaN: {e}")
        if not leaders:
            print("--ctx 无任何领先者数据，中止")
            return 2

    exit_cfg = {"tp1_pct": args.tp1, "tp1_ratio": args.tp1_ratio,
                "sl_mode": args.sl_mode, "sl_pct": args.sl_pct,
                "trail_with_st": bool(args.trail)}

    # ── 池化 / 单品种 ──
    per_sym_stats = []
    data_files = []
    if args.syms:
        syms = (mf.SYMS_1H if args.syms == "all"
                else [s.strip().upper() for s in args.syms.split(",")])
        samples, sym_names = [], []
        print(f"[1/4] 池化模式：{len(syms)} 个品种 ...")
        for k, sym in enumerate(syms):
            try:
                if leaders and sym in leaders:
                    path = None
                    candles = leaders[sym]
                else:
                    path, candles = mf.load_candles(sym, args.tf)
            except FileNotFoundError as e:
                print(f"      跳过 {sym}: {e}")
                continue
            try:
                ds_k = mf.build_dataset(candles, args.periods, args.mult,
                                        exit_cfg, fee_rate=args.fee,
                                        sym_id=len(sym_names), tf=args.tf,
                                        leaders=leaders)
            except ValueError as e:
                print(f"      跳过 {sym}: {e}")
                continue
            samples += ds_k["samples"]
            sym_names.append(sym)
            if path:
                data_files.append(path)
            ls_k = ds_k["label_stats"]
            per_sym_stats.append({
                "symbol": sym, "n": ls_k["n"], "win": ls_k["win"],
                "win_rate": round(ls_k["win"] / ls_k["n"] * 100, 1),
                "ret_sum_pct": ls_k["ret_sum_pct"]})
            print(f"      {sym}: {ls_k['n']} 样本（胜率 "
                  f"{ls_k['win'] / ls_k['n'] * 100:.1f}%）")
        if len(samples) < 100:
            print("池化样本不足，中止")
            return 2
        ds = {"samples": samples,
              "label_stats": {
                  "n": len(samples),
                  "win": sum(s["label"] for s in samples),
                  "lose": len(samples) - sum(s["label"] for s in samples),
                  "ret_sum_pct": round(sum(s["pnl_pct"] for s in samples), 2)},
              "engine_summary": None}
        sym_display = "+".join(sym_names)
        feature_names = (mf.FEATURE_NAMES + (mf.CTX_FEATURES if args.ctx else [])
                         + ["sym_id"])
        feature_set = (mf.POOLED_CTX_FEATURE_SET if args.ctx
                       else mf.POOLED_FEATURE_SET)
        data_file = data_files[0] if data_files else "pooled"
        ls = ds["label_stats"]
        print(f"      合计 {ls['n']} 样本（胜率 "
              f"{ls['win'] / ls['n'] * 100:.1f}%）")
    else:
        print(f"[1/4] 载入 {args.sym} {args.tf} 数据 ...")
        data_file, candles = mf.load_candles(args.sym, args.tf)
        print(f"      {os.path.basename(data_file)}: {len(candles)} 根")

        print(f"[2/4] 构建数据集（ST {args.periods}×{args.mult}，出场 {exit_cfg}）...")
        ds = mf.build_dataset(candles, args.periods, args.mult, exit_cfg,
                              fee_rate=args.fee, tf=args.tf, leaders=leaders)
        sym_display = args.sym
        feature_names = mf.FEATURE_NAMES + (mf.CTX_FEATURES if args.ctx else [])
        feature_set = mf.CTX_FEATURE_SET if args.ctx else mf.FEATURE_SET
        ls = ds["label_stats"]
        print(f"      样本 {ls['n']}（盈 {ls['win']} / 亏 {ls['lose']}，胜率 "
              f"{ls['win'] / ls['n'] * 100:.1f}%），标签口径引擎全样本 ret_sum "
              f"{ls['ret_sum_pct']}%")

    print(f"[3/4] purged walk-forward：{args.folds} 折，embargo {args.embargo} 根 ...")
    model_mod = MODEL_POOL[args.model]
    wf = ep.run_walk_forward(ds["samples"], model_mod,
                             n_folds=args.folds, embargo_bars=args.embargo,
                             bar_ms=BAR_MS[args.tf], min_frac=args.min_frac)
    agg = wf["aggregate"]
    n_hist = len(ex.list_experiments(10000))
    v = ep.verdict(agg, n_hist + 1)

    print(f"[4/4] 写报告并注册实验 ...")
    os.makedirs(REPORT_DIR, exist_ok=True)
    ts = time.strftime("%Y%m%d_%H%M%S")
    report_path = os.path.join(
        REPORT_DIR, f"{sym_display[:20]}_{args.tf}_{args.model}_{ts}.json")

    exp_id = ex.register_experiment(
        model=args.model, symbol=sym_display, tf=args.tf,
        data_file=data_file, st_periods=args.periods,
        st_multiplier=args.mult, label_cfg=exit_cfg,
        feature_set=feature_set, n_samples=ls["n"], n_win=ls["win"])
    for r in wf["folds"]:
        ex.add_result(exp_id, r["fold"], r.get("n_train", 0),
                      r.get("n_valid", 0), r.get("threshold"),
                      {k: v2 for k, v2 in r.items() if k != "fold"})
    ex.add_result(exp_id, -1, 0, agg["base_n"], None,
                  {"aggregate": {k: v2 for k, v2 in agg.items()
                                 if k != "fold_rows"}})
    ex.set_decision(exp_id, v["state"],
                    f"delta_ret={agg['delta_ret_pct']}% delta_pf={agg['delta_pf']}"
                    f" 稳定 {agg['folds_positive']}/{len(agg['fold_rows'])} 折")

    # 全样本重要性（参考用，正式归因以逐折训练段模型为准）
    full_model = model_mod.fit([s["feat"] for s in ds["samples"]],
                               [s["label"] for s in ds["samples"]])
    report = {
        "experiment_id": exp_id,
        "symbol": sym_display, "tf": args.tf,
        "pooled": bool(args.syms),
        "per_symbol_stats": per_sym_stats,
        "st": {"periods": args.periods, "multiplier": args.mult},
        "exit_cfg": exit_cfg, "fee_rate": args.fee,
        "feature_set": feature_set,
        "feature_names": feature_names,
        "label_stats": ls,
        "engine_full_sample": ds["engine_summary"],
        "walk_forward": wf,
        "verdict": v,
        "feature_importance_full": model_mod.feature_importance(full_model),
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    with open(report_path, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=1)

    _print_report(agg, v, report_path, exp_id)
    return 0 if v["passed"] else 1


def _print_report(agg: dict, v: dict, report_path: str, exp_id: int) -> None:
    print()
    print("=" * 64)
    print(f"实验 #{exp_id}  purged WF {agg['n_folds']} 折汇总（样本外）")
    print("=" * 64)
    print(f"  基线（全部信号）: n={agg['base_n']}  ret_sum={agg['base_ret_sum_pct']}%"
          f"  PF={agg['base_pf']}")
    print(f"  AI 放行 (p≥阈):  n={agg['ai_n']}  ret_sum={agg['ai_ret_sum_pct']}%"
          f"  PF={agg['ai_pf']}  胜率={agg['ai_win_rate']}")
    print(f"  增量: ret {agg['delta_ret_pct']:+.2f}%  PF×{agg['delta_pf']}"
          f"  汇总 AUC={agg['auc_pooled']}")
    print("-" * 64)
    for r in agg["fold_rows"]:
        print(f"  折{r['fold']}: thr={r['threshold']}  n={r['n_valid']}"
              f"  AUC={r['auc']}  AI {r['ai']['ret_sum_pct']:+.2f}%"
              f" vs 基线 {r['base']['ret_sum_pct']:+.2f}%"
              f" → delta {r['delta_ret_pct']:+.2f}%")
    print("-" * 64)
    ok = "✅" if v["checks"]["delta_ret_positive"] else "❌"
    print(f"  门槛1 增量收益>0        {ok}")
    ok = "✅" if v["checks"]["delta_pf_above_bar"] else "❌"
    print(f"  门槛2 增量PF≥{v['threshold_pf']}     {ok}")
    ok = "✅" if v["checks"]["fold_stability"] else "❌"
    print(f"  门槛3 折间稳定≥2/3      {ok}（实际 {agg['folds_positive']}"
          f"/{len(agg['fold_rows'])}）")
    ok = "✅" if v["checks"]["enough_trades"] else "❌"
    print(f"  门槛4 放行数≥30         {ok}（实际 {agg['ai_n']}）")
    state = "通过（wf_pass）" if v["passed"] else "未通过（wf_fail）"
    print(f"\n  判定: {state}")
    print(f"  报告: {report_path}")


if __name__ == "__main__":
    sys.exit(main())
