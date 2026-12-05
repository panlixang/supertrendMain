# -*- coding: utf-8 -*-
"""因果 2 状态高斯 HMM —— regime 对照实验的挑战者。

方法论约束（写死）：
  - 观测 = 对数收益序列（1 根 K 线一个观测）
  - EM（Baum-Welch）只在【训练段】收益上拟合；验证段的
    p_favorable 由前向滤波产生 —— 参数固定 + 递推因果，无前视
  - favorable 状态 = |mu|/sigma（信噪比）更大的那个状态
    （ST 双向交易，高信噪比 = 可跟趋势，与方向无关）
  - 阈值固定 0.5，先验给定，不在测试段调 —— 多试一个阈值就是一次新实验
    （多重检验收紧机制会记账）

不依赖 hmmlearn（Python 3.15 无预编译 wheel），纯 numpy 实现。
"""
from __future__ import annotations

import numpy as np

MAX_ITER = 60
TOL = 1e-5
MIN_VAR = 1e-12


def fit_params(r: np.ndarray) -> dict:
    """Baum-Welch 拟合 2 状态高斯 HMM。r = 对数收益 1D 数组。"""
    r = np.asarray(r, dtype=float)
    T = len(r)
    mu_all, sd_all = float(np.mean(r)), float(np.std(r)) or 1e-6
    # 初始拆分：按 |r| 中位数分高低波动两状态，mu 共享均值
    hi = np.abs(r) > np.median(np.abs(r))
    params = {
        "mu": np.array([mu_all, mu_all]),
        "sd": np.array([max(sd_all * (0.7 if hi.mean() > 0.5 else 1.0), MIN_VAR),
                        max(sd_all * (1.3 if hi.mean() > 0.5 else 1.0), MIN_VAR)]),
        "pi": np.array([0.5, 0.5]),
        "A": np.array([[0.95, 0.05], [0.05, 0.95]]),
    }
    prev_ll = -np.inf
    for _ in range(MAX_ITER):
        # ── E-step：对数域前向-后向 ──
        log_b = _log_emission(r, params)             # (T, 2)
        log_a = np.log(np.maximum(params["A"], 1e-300))
        alpha = np.zeros((T, 2))
        alpha[0] = np.log(params["pi"]) + log_b[0]
        for t in range(1, T):
            m = np.max(alpha[t - 1])
            alpha[t] = (m + np.log(np.exp(alpha[t - 1] - m + log_a).sum(axis=0))
                        ) + log_b[t]
        beta = np.zeros((T, 2))
        for t in range(T - 2, -1, -1):
            m = np.max(beta[t + 1] + log_b[t + 1])
            beta[t] = m + np.log(
                np.exp(log_a + (beta[t + 1] + log_b[t + 1] - m)[None, :]).sum(axis=1))
        ll = _log_norm(alpha)
        gamma = np.clip(np.exp(np.clip(alpha + beta - ll[:, None],
                                       -700.0, 700.0)), 0.0, 1.0)  # (T,2) 平滑概率
        # xi 累计（对数域按总似然归一）
        log_xi_num = (alpha[:-1, :, None] + log_a[None, :, :]
                      + log_b[1:, None, :] + beta[1:, None, :])
        log_xi_num -= ll[-1]
        xi_sum = _safe_exp(log_xi_num).sum(axis=0)               # (2,2)
        # ── M-step ──
        w = gamma.sum(axis=0) + 1e-12
        pi0 = gamma[0] / max(gamma[0].sum(), 1e-300)
        params["pi"] = pi0 if np.all(np.isfinite(pi0)) else np.array([0.5, 0.5])
        params["A"] = xi_sum / w[:, None]
        for k in range(2):
            gk = gamma[:, k]
            mu = float((gk * r).sum() / w[k])
            var = float((gk * (r - mu) ** 2).sum() / w[k])
            params["mu"][k] = mu
            params["sd"][k] = max(np.sqrt(max(var, MIN_VAR)), MIN_VAR)
        ll_val = float(ll[-1])                                   # 总对数似然
        if abs(ll_val - prev_ll) < TOL * (1 + abs(prev_ll)):
            break
        prev_ll = ll_val
    return params


def favorable_index(params: dict) -> int:
    """信噪比 |mu|/sigma 更大的状态 = 可跟趋势状态。"""
    snr = np.abs(params["mu"]) / params["sd"]
    return int(np.argmax(snr))


def filtered_prob(r: np.ndarray, params: dict, fav: int) -> np.ndarray:
    """前向滤波：每根的 favorable 状态后验概率（只用 t 及之前信息）。"""
    r = np.asarray(r, dtype=float)
    T = len(r)
    log_b = _log_emission(r, params)
    log_a = np.log(params["A"])
    alpha = np.zeros((T, 2))
    alpha[0] = np.log(np.maximum(params["pi"], 1e-300)) + log_b[0]
    for t in range(1, T):
        m = np.max(alpha[t - 1])
        alpha[t] = (m + np.log(np.exp(alpha[t - 1] - m + log_a).sum(axis=0))
                    ) + log_b[t]
    norm = _log_norm(alpha)
    p = np.exp(alpha - norm[:, None])
    return p[:, fav]


def favorable_prob(r_fit: np.ndarray, r_all: np.ndarray,
                   thr: float = 0.5) -> np.ndarray:
    """便捷入口：训练段拟合 → 全序列滤波 → bool 数组（p_fav ≥ thr）。"""
    params = fit_params(r_fit)
    return filtered_prob(r_all, params, favorable_index(params)) >= thr


def _log_emission(r: np.ndarray, params: dict) -> np.ndarray:
    sd = np.maximum(params["sd"], MIN_VAR)[None, :]
    z = (r[:, None] - params["mu"][None, :]) / sd
    return (-0.5 * z ** 2 - np.log(sd) - 0.5 * np.log(2 * np.pi))


def _log_norm(alpha: np.ndarray) -> np.ndarray:
    m = np.max(alpha, axis=1)
    return m + np.log(np.exp(alpha - m[:, None]).sum(axis=1))


def _safe_exp(x: np.ndarray) -> np.ndarray:
    return np.exp(np.clip(x, -700.0, 700.0))
