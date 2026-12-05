# -*- coding: utf-8 -*-
"""XGBoost meta-labeling 对照模型（原生 API，不依赖 scikit-learn）。

与 LightGBM 同族异构对照：正则化路径不同（max_depth vs num_leaves）。
NaN 缺失值原生支持，与 LightGBM 同一口径。
"""
from __future__ import annotations

import numpy as np

PARAMS = {
    "objective": "binary:logistic",
    "eval_metric": "logloss",
    "learning_rate": 0.05,
    "max_depth": 5,
    "min_child_weight": 10,
    "subsample": 0.8,
    "colsample_bytree": 0.8,
    "reg_lambda": 1.0,
    "seed": 42,
}
NUM_ROUNDS = 300


def fit(X, y, seed: int = 42):
    import xgboost as xgb
    params = {**PARAMS, "seed": seed}
    dtrain = xgb.DMatrix(np.array(X, dtype=float),
                         label=np.array(y, dtype=float))
    return xgb.train(params, dtrain, num_boost_round=NUM_ROUNDS)


def predict(model, X) -> list[float]:
    import xgboost as xgb
    dm = xgb.DMatrix(np.array(X, dtype=float))
    return list(model.predict(dm))


def feature_importance(model) -> list[dict]:
    scores = model.get_score(importance_type="gain")
    tot = float(sum(scores.values())) or 1.0
    return sorted(
        ({"i": int(k.lstrip("f")), "gain": round(v / tot, 4)}
         for k, v in scores.items()),
        key=lambda x: -x["gain"])
