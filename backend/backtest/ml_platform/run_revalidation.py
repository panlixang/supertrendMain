# -*- coding: utf-8 -*-
"""双月自动复验套件 —— 把已裁决实验按同口径重跑，盯漂移与晋级信号。

背景：2026-12-05 八轮实验（#1-#8）将"增量预测"方向整体证伪。本套件把这些
实验固化为固定清单，随 auto_reopt 双月重跑，回答两个问题：
  1) 漂移检测：基线 OOS 指标（ret_sum/PF/AUC）相对上次复验变化是否超阈值
  2) 晋级信号：是否有实验从 wf_fail 翻转为 wf_pass（市场结构变化的信号，
     翻转即触发人工评审——多重检验收紧机制使这种翻转天然保守）

套件（先验固定，与裁决实验同口径）：
  btc_1h_lgbm          实验#1  BTC 1h 单品种
  pooled_1h_lgbm       实验#2  13 品种池化 1h
  pooled_30m_lgbm      实验#6  池化 30m
  pooled_30m_ctx       实验#8  池化 30m + 跨品种上下文
  regime_compare_1h    实验#4  ER/打分制/HMM 对照
  hmm_weighted_1h      实验#5  HMM 降权三臂（--fast 跳过，最耗时）

用法：
  py backend/backtest/ml_platform/run_revalidation.py           # 全套件
  py backend/backtest/ml_platform/run_revalidation.py --fast    # 跳过 HMM 两项
输出：
  reports/revalidation_{date}.json + revalidation_latest.json（漂移对照基准）
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.normpath(os.path.join(HERE, "..", "..", ".."))
REPORT_DIR = os.path.join(HERE, "reports")
LATEST = os.path.join(REPORT_DIR, "revalidation_latest.json")
PY = sys.executable or "py"

# (名称, 脚本, 参数, 快速模式可跳过)
SUITE = [
    ("btc_1h_lgbm", "run_report.py",
     ["--tf", "1H", "--model", "lgbm_meta"], False),
    ("pooled_1h_lgbm", "run_report.py",
     ["--syms", "all", "--tf", "1H", "--model", "lgbm_meta"], False),
    ("pooled_30m_lgbm", "run_report.py",
     ["--syms", "all", "--tf", "30m", "--model", "lgbm_meta"], False),
    ("pooled_30m_ctx", "run_report.py",
     ["--syms", "all", "--tf", "30m", "--model", "lgbm_meta", "--ctx"], False),
    ("regime_compare_1h", "run_regime_compare.py",
     ["--syms", "all", "--tf", "1H"], False),
    ("hmm_weighted_1h", "run_hmm_weighted.py",
     ["--syms", "all", "--tf", "1H"], True),
]

# 漂移检测阈值（相对上次复验）
DRIFT_RET_PCT = 25.0     # 基线 ret_sum 相对变化 %
DRIFT_PF_ABS = 0.10      # 基线 PF 绝对变化


def run_one(name: str, script: str, args: list[str]) -> dict:
    """跑单个实验，从 stdout 抓报告路径并读回摘要。"""
    cmd = [PY, os.path.join(HERE, script)] + args
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=3600,
                       cwd=ROOT)
    out = (p.stdout or "") + (p.stderr or "")
    m = re.search(r"报告:\s*(\S+\.json)", out)
    entry: dict = {"name": name, "script": script, "returncode": p.returncode}
    if not m:
        entry["error"] = f"未找到报告路径（rc={p.returncode}）\n{out[-600:]}"
        return entry
    with open(m.group(1), encoding="utf-8") as f:
        rep = json.load(f)
    entry["report"] = m.group(1)
    verdict = rep.get("verdict") or {}
    entry["verdict"] = "wf_pass" if verdict.get("passed") else "wf_fail"
    agg = (rep.get("walk_forward") or {}).get("aggregate") or {}
    if agg.get("base_ret_sum_pct") is not None:
        # run_report 结构
        entry["base_ret_sum_pct"] = agg.get("base_ret_sum_pct")
        entry["base_pf"] = agg.get("base_pf")
        entry["auc"] = agg.get("auc_pooled")
        entry["delta_ret_pct"] = round(agg.get("delta_ret_pct") or 0.0, 2)
        entry["checks"] = verdict.get("checks")
    elif "aggregate" in rep and "base" in rep.get("aggregate", {}):
        # run_regime_compare 结构：aggregate.base / er_gate / score60 / hmm
        agg = rep["aggregate"]
        entry["base_ret_sum_pct"] = agg["base"].get("ret_sum_pct")
        entry["base_pf"] = agg["base"].get("pf")
        entry["auc"] = None
        entry["delta_ret_pct"] = round(rep.get("deltas", {}).get("hmm") or 0.0, 2)
        entry["checks"] = rep.get("checks")
        entry["verdict"] = ("wf_pass" if all((rep.get("checks") or {}).values())
                            else "wf_fail")
    elif "aggregate" in rep and "baseline" in rep.get("aggregate", {}):
        # run_hmm_weighted 结构：aggregate.baseline / weighted / blocked
        agg = rep["aggregate"]
        entry["base_ret_sum_pct"] = agg["baseline"].get("total_ret_pct")
        entry["base_pf"] = None
        entry["auc"] = None
        entry["delta_ret_pct"] = round(
            (agg["weighted"]["total_ret_pct"]
             - agg["baseline"]["total_ret_pct"]), 2)
        entry["checks"] = rep.get("checks")
        entry["verdict"] = ("wf_pass" if all((rep.get("checks") or {}).values())
                            else "wf_fail")
    else:
        entry["error"] = "报告结构无法识别"
    return entry


def drift_check(new: list[dict], prev: dict | None) -> list[str]:
    flags: list[str] = []
    if not prev:
        return ["首次复验：本次结果成为后续漂移对照基准"]
    prev_by = {e["name"]: e for e in prev.get("experiments", [])}
    for e in new:
        pe = prev_by.get(e["name"])
        if not pe:
            continue
        if pe.get("verdict") == "wf_fail" and e.get("verdict") == "wf_pass":
            flags.append(f"⚠️ 晋级信号：{e['name']} 由 wf_fail 翻转为 wf_pass，"
                         f"需人工评审（多重检验门槛已随实验数收紧）")
        br, pr = e.get("base_ret_sum_pct"), pe.get("base_ret_sum_pct")
        if br is not None and pr:
            rel = (br - pr) / abs(pr) * 100
            if abs(rel) > DRIFT_RET_PCT:
                flags.append(f"⚠️ 基线漂移：{e['name']} 基线 ret_sum "
                             f"{pr:.2f}% → {br:.2f}%（{rel:+.1f}%）")
        bp, pp = e.get("base_pf"), pe.get("base_pf")
        if bp and pp and abs(bp - pp) > DRIFT_PF_ABS:
            flags.append(f"⚠️ 基线漂移：{e['name']} 基线 PF {pp} → {bp}")
    return flags


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--fast", action="store_true",
                    help="跳过 HMM 两项（最耗时），只跑树模型四项")
    args = ap.parse_args()

    os.makedirs(REPORT_DIR, exist_ok=True)
    prev = None
    if os.path.exists(LATEST):
        with open(LATEST, encoding="utf-8") as f:
            prev = json.load(f)

    results = []
    for name, script, sargs, skippable in SUITE:
        if args.fast and skippable:
            results.append({"name": name, "skipped": True})
            print(f"[跳过] {name}（--fast）")
            continue
        t0 = time.time()
        print(f"[运行] {name} ...", flush=True)
        e = run_one(name, script, sargs)
        e["seconds"] = round(time.time() - t0, 1)
        results.append(e)
        if "error" in e:
            print(f"       失败：{e['error'][:200]}")
        else:
            print(f"       {e['verdict']}  基线 ret_sum={e['base_ret_sum_pct']}%"
                  f"  PF={e['base_pf']}  AUC={e['auc']}  "
                  f"delta={e['delta_ret_pct']}%  ({e['seconds']}s)")

    flags = drift_check([e for e in results if "skipped" not in e], prev)
    today = time.strftime("%Y-%m-%d")
    summary = {"date": today, "mode": "fast" if args.fast else "full",
               "experiments": results, "flags": flags}
    path = os.path.join(REPORT_DIR,
                        f"revalidation_{time.strftime('%Y%m%d')}.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=1)
    with open(LATEST, "w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=1)

    print()
    print("=" * 60)
    print(f"复验摘要 {today}（{summary['mode']}）")
    print("=" * 60)
    for e in results:
        if "skipped" in e:
            print(f"  {e['name']:<22} 跳过")
        elif "error" in e:
            print(f"  {e['name']:<22} 运行失败")
        else:
            print(f"  {e['name']:<22} {e['verdict']}  Δ{e['delta_ret_pct']}%")
    print("-" * 60)
    if flags:
        for f2 in flags:
            print(f"  {f2}")
    else:
        print("  无漂移，无晋级信号")
    print(f"  报告: {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
