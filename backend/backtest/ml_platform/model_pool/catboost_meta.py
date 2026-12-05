# -*- coding: utf-8 -*-
"""CatBoost meta-labeling 对照模型。

与 LightGBM 对照的价值：对类别特征（sym_id）原生处理 + 对小样本更稳健的
有序提升（ordered boosting）。池化 13 品种时 sym_id 列走 cat_features。
"""
from __future__ import annotations

import numpy as np

PARAMS = {
    "iterations": 600,
    "learning_rate": 0.05,
    "depth": 6,
    "l2_leaf_reg": 3.0,
    "loss_function": "Logloss",
    "eval_metric": "AUC",
    "random_seed": 42,
    "verbose": False,
    "allow_writing_files": False,
}
SYM_COL = -1        # 池化模式下最后一列是 sym_id


def fit(X, y, seed: int = 42):
    from catboost import CatBoostClassifier
    params = {**PARAMS, "random_seed": seed}
    # 单品种（无 sym_id 列）时也按普通列处理，无 cat_features
    has_sym = len(np.array(X, dtype=float)[0]) > 26
    cat = ([SYM_COL] if has_sym else None)
    m = CatBoostClassifier(**params, cat_features=cat)
    m.fit(np.array(X, dtype=float), np.array(y, dtype=float))
    return m


def predict(model, X) -> list[float]:
    return list(model.predict_proba(np.array(X, dtype=float))[:, 1])


def feature_importance(model) -> list[dict]:
    imp = model.get_feature_importance()
    tot = float(sum(imp)) or 1.0
    return sorted(
        ({"i": j, "gain": round(float(v) / tot, 4)} for j, v in enumerate(imp)),
        key=lambda x: -x["gain"])
