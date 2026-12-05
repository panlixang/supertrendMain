# -*- coding: utf-8 -*-
"""统一模型接口。每个模型一个文件，实现：

    fit(X, y, seed=42) -> model
    predict(model, X)  -> list[float]   # 概率 0~1
"""
