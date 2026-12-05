# -*- coding: utf-8 -*-
"""统一评审协议 —— 平台的裁判，硬门槛不过即淘汰。

Purged Walk-Forward：
  - 按时间把样本等分为 n_folds 段，逐段做验证集（expanding window）
  - Purge：训练集只保留 exit_ts 早于验证段起点的样本 —— 持仓横跨边界的
    训练样本其标签用了验证段的价格，必须剔除（金融重叠标签的标准防泄漏法）
  - 可选 embargo：边界前再加一段禁入带，默认 0（purge 已消除重叠）

评审门槛（run_report 汇总判定）：
  1) 汇总样本外增量收益 > 0（AI 放行集 ret_sum − 全信号基线 ret_sum）
  2) 汇总增量 PF > 1.05
  3) 折间稳定性：≥ 2/3 折增量为正
  4) 多重检验：实验次数越多，增量门槛越紧（见 tightening()）
"""
from __future__ import annotations

import math


def purged_folds(samples: list[dict], n_folds: int = 6,
                 embargo_bars: int = 0, bar_ms: int = 3600_000) -> list[dict]:
    """返回 [{train: [...], valid: [...], start_ts, end_ts}, ...]"""
    ss = sorted(samples, key=lambda s: s["ts"])
    n = len(ss)
    if n < n_folds * 10:
        raise ValueError(f"样本 {n} 不足以切 {n_folds} 折")
    edges = [round(n * k / n_folds) for k in range(n_folds + 1)]
    folds = []
    embargo_ms = embargo_bars * bar_ms
    for k in range(n_folds):
        valid = ss[edges[k]:edges[k + 1]]
        t0 = valid[0]["ts"] - embargo_ms
        train = [s for s in ss if s["exit_ts"] < t0]
        folds.append({"train": train, "valid": valid,
                      "start_ts": valid[0]["ts"],
                      "end_ts": valid[-1]["ts"]})
    return folds


def metrics_at_idx(idx: list[int], labels: list[int],
                   rets: list[float]) -> dict:
    """对给定下标集合算指标（汇总 AI 放行集用）。"""
    m = {"n": len(idx)}
    if not idx:
        return {**m, "win_rate": None, "pf": None,
                "ret_sum_pct": 0.0, "avg_ret_pct": 0.0}
    wins = sum(1 for k in idx if labels[k] == 1)
    gains = sum(rets[k] for k in idx if rets[k] > 0)
    losses = -sum(rets[k] for k in idx if rets[k] < 0)
    m.update({
        "win_rate": round(wins / len(idx), 3),
        "pf": round(gains / losses, 3) if losses > 0 else
              (99.0 if gains > 0 else None),
        "ret_sum_pct": round(sum(rets[k] for k in idx) * 100, 2),
        "avg_ret_pct": round(sum(rets[k] for k in idx) / len(idx) * 100, 4),
    })
    return m


def metrics_at(probs: list[float], labels: list[int], rets: list[float],
               thr: float | None) -> dict:
    """thr=None 表示基线（全量）。ret_sum 为逐笔收益率简单加总（%，未复利）。"""
    if thr is None:
        idx = list(range(len(labels)))
    else:
        idx = [k for k in range(len(labels)) if probs[k] >= thr]
    m = {"n": len(idx)}
    if not idx:
        return {**m, "win_rate": None, "pf": None,
                "ret_sum_pct": 0.0, "avg_ret_pct": 0.0}
    wins = sum(1 for k in idx if labels[k] == 1)
    gains = sum(rets[k] for k in idx if rets[k] > 0)
    losses = -sum(rets[k] for k in idx if rets[k] < 0)
    m.update({
        "win_rate": round(wins / len(idx), 3),
        "pf": round(gains / losses, 3) if losses > 0 else
              (99.0 if gains > 0 else None),
        "ret_sum_pct": round(sum(rets[k] for k in idx) * 100, 2),
        "avg_ret_pct": round(sum(rets[k] for k in idx) / len(idx) * 100, 4),
    })
    return m


def select_threshold(train_probs: list[float], train_labels: list[int],
                     train_rets: list[float], min_frac: float = 0.3,
                     thr_min: float = 0.50, thr_max: float = 0.90,
                     thr_step: float = 0.05) -> float:
    """阈值只在训练段选：最大 PF，且放行数 ≥ max(10, 30%×训练样本)。"""
    min_n = max(10, int(len(train_labels) * min_frac))
    best_thr, best_pf = thr_min, -1.0
    t = thr_min
    while t <= thr_max + 1e-9:
        m = metrics_at(train_probs, train_labels, train_rets, t)
        if m["n"] >= min_n and m["pf"] is not None and m["pf"] > best_pf:
            best_pf, best_thr = m["pf"], round(t, 2)
        t += thr_step
    return best_thr


def auc(probs: list[float], labels: list[int]) -> float | None:
    pos = [p for p, y in zip(probs, labels) if y == 1]
    neg = [p for p, y in zip(probs, labels) if y == 0]
    if not pos or not neg:
        return None
    wins = ties = 0
    for xp in pos:
        for xn in neg:
            if xp > xn:
                wins += 1
            elif xp == xn:
                ties += 1
    return round((wins + 0.5 * ties) / (len(pos) * len(neg)), 3)


def tightening(n_experiments: int) -> float:
    """多重检验校正：同一平台跑的实验越多，要求的汇总增量越大。

    增量门槛 = 1.05 × (1 + 0.05 × min(n_experiments, 20))
    即第 1 次实验要求增量 PF > 1.05，第 20 次起要求 > 2.10 封顶。
    """
    return round(1.05 * (1 + 0.05 * min(max(n_experiments - 1, 0), 20)), 3)


def verdict(agg: dict, n_experiments: int = 1) -> dict:
    """按四条门槛给汇总判定。agg = run_walk_forward 的汇总行。"""
    thr_pf = tightening(n_experiments)
    checks = {
        "delta_ret_positive": agg["ai_ret_sum_pct"] > agg["base_ret_sum_pct"],
        "delta_pf_above_bar": (agg["delta_pf"] is not None
                               and agg["delta_pf"] >= thr_pf),
        "fold_stability": agg["folds_positive"] >= math.ceil(agg["n_folds"] * 2 / 3),
        "enough_trades": agg["ai_n"] >= 30,
    }
    passed = all(checks.values())
    return {"passed": passed, "threshold_pf": thr_pf,
            "checks": checks,
            "state": "wf_pass" if passed else "wf_fail"}


def run_walk_forward(samples: list[dict], model_mod, n_folds: int = 6,
                     embargo_bars: int = 0, bar_ms: int = 3600_000,
                     min_frac: float = 0.3, seed: int = 42) -> dict:
    """跑完整 purged walk-forward。model_mod 需提供 fit(X, y, seed) / predict(m, X)。

    返回 {"folds": [...], "aggregate": {...}}，aggregate 里含汇总判定所需字段。
    """
    folds = purged_folds(samples, n_folds, embargo_bars, bar_ms)
    rows = []
    pooled_p, pooled_y, pooled_r = [], [], []
    for k, fd in enumerate(folds):
        tr, va = fd["train"], fd["valid"]
        if len(tr) < 50 or len(va) < 10:
            rows.append({"fold": k, "skipped": True,
                         "n_train": len(tr), "n_valid": len(va)})
            continue
        Xtr = [s["feat"] for s in tr]; ytr = [s["label"] for s in tr]
        Rtr = [s["pnl_pct"] / 100.0 for s in tr]
        Xva = [s["feat"] for s in va]; yva = [s["label"] for s in va]
        Rva = [s["pnl_pct"] / 100.0 for s in va]

        model = model_mod.fit(Xtr, ytr, seed=seed + k)
        ptr = model_mod.predict(model, Xtr)
        pva = model_mod.predict(model, Xva)

        thr = select_threshold(ptr, ytr, Rtr, min_frac)
        ai = metrics_at(pva, yva, Rva, thr)
        base = metrics_at(pva, yva, Rva, None)
        rows.append({
            "fold": k, "n_train": len(tr), "n_valid": len(va),
            "threshold": thr, "auc": auc(pva, yva),
            "ai": ai, "base": base,
            "delta_ret_pct": round(ai["ret_sum_pct"] - base["ret_sum_pct"], 2),
            "delta_pf": _delta_pf(ai["pf"], base["pf"]),
        })
        pooled_p += pva; pooled_y += yva; pooled_r += Rva

    # 汇总：把全部验证段拼成一个大 OOS 集合，用各折自己的阈值重新筛
    ok_rows = [r for r in rows if not r.get("skipped")]
    pooled_thr = []
    pooled_idx = []
    cursor = 0
    for r, fd in zip(ok_rows, [f for f in folds
                               if len(f["train"]) >= 50 and len(f["valid"]) >= 10]):
        nv = len(fd["valid"])
        for j in range(nv):
            if pooled_p[cursor + j] >= r["threshold"]:
                pooled_idx.append(cursor + j)
        cursor += nv
    agg_ai = metrics_at_idx(pooled_idx, pooled_y, pooled_r)
    agg_base = metrics_at(pooled_p, pooled_y, pooled_r, None)
    aggregate = {
        "n_folds": n_folds,
        "ai_n": agg_ai["n"], "ai_ret_sum_pct": agg_ai["ret_sum_pct"],
        "ai_pf": agg_ai["pf"], "ai_win_rate": agg_ai["win_rate"],
        "base_n": agg_base["n"], "base_ret_sum_pct": agg_base["ret_sum_pct"],
        "base_pf": agg_base["pf"],
        "delta_ret_pct": round(agg_ai["ret_sum_pct"] - agg_base["ret_sum_pct"], 2),
        "delta_pf": _delta_pf(agg_ai["pf"], agg_base["pf"]),
        "auc_pooled": auc(pooled_p, pooled_y),
        "folds_positive": sum(1 for r in ok_rows if r["delta_ret_pct"] > 0),
        "fold_rows": ok_rows,
    }
    return {"folds": rows, "aggregate": aggregate}


def _delta_pf(ai_pf, base_pf):
    """PF 增量：相对基线 PF 的提升倍数；基线无 PF 时以 AI PF 计。"""
    if ai_pf is None:
        return None
    if base_pf in (None, 0):
        return round(ai_pf, 3)
    return round(ai_pf / base_pf, 3)
