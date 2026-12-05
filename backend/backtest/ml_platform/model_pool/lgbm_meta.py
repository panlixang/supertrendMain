# -*- coding: utf-8 -*-
"""LightGBM meta-labeling 主力模型。

超参沿用上一轮试验（ai_learn.py）口径便于对比：lr 0.05 / 31 叶 / 300 轮 /
ff 0.8 / bf 0.8，只加 early stopping 不加别的花活。树模型在本数据量级
（BTC 1h 六年约 2000+ 翻转）是最难过拟合出幻觉的方向，故作主力。
"""
from __future__ import annotations

import lightgbm as lgb
import numpy as np

PARAMS = {
    "objective": "binary",
    "metric": ["binary_logloss", "auc"],
    "learning_rate": 0.05,
    "num_leaves": 31,
    "min_child_samples": 15,
    "feature_fraction": 0.8,
    "bagging_fraction": 0.8,
    "bagging_freq": 1,
    "seed": 42,
    "verbose": -1,
}
NUM_ROUNDS = 300


def fit(X, y, seed: int = 42):
    params = {**PARAMS, "seed": seed}
    ds = lgb.Dataset(np.array(X, dtype=float),
                     label=np.array(y, dtype=float))
    return lgb.train(params, ds, num_boost_round=NUM_ROUNDS)


def predict(model, X) -> list[float]:
    return list(model.predict(np.array(X, dtype=float)))


def feature_importance(model) -> list[dict]:
    imp = model.feature_importance(importance_type="gain")
    tot = float(imp.sum()) or 1.0
    return sorted(
        ({"i": j, "gain": round(float(imp[j]) / tot, 4)} for j in range(len(imp))),
        key=lambda x: -x["gain"])
