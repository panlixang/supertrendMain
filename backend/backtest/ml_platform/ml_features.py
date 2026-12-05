# -*- coding: utf-8 -*-
"""特征与标签构建 —— meta-labeling 数据集生成。

定位（与 v3 定稿对齐）：ML 不预测价格方向，只预测【ST 翻转信号的质量】。
标签 = 该信号按线上出场口径走完一整笔的盈亏是否 > 0。

口径（写死，不许漂移）：
  - 信号来自线上 ST 参数（默认 BTC 1h：11×6，可用 --periods/--mult 覆盖）
  - 标签由 backtest_engine 全口径仿真产生：翻转即平旧仓+开新仓、ST 线初始
    止损(sl_mode=st)、TP1 分批+保本移损、手续费双边计入。不用简化公式，
    保证标签与实盘执行是同一套代码（position.py / backtest_engine.py）。
  - 特征只用翻转根 i 及之前的数据（全部序列因果，一次预计算后逐点取值）
  - v3 特征（mom5/atr_contract50/st_dist_change/flip50/er20 等）固定用
    ST(10,3) 辅助线计算，与线上 signal_v3.features_from_candles 同口径 ——
    将来先验接入 v3_decide 时特征分布不会漂移。

特征组：
  base 15 个：继承 ai_learn.py（上一轮试验）的特征骨架
  v3    11 个：signal_v3 打分闸门在用的特征（线上口径）
  None 一律转 NaN，LightGBM 原生处理缺失值。
"""
from __future__ import annotations

import bisect
import json
import math
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
BACKEND = os.path.normpath(os.path.join(HERE, "..", ".."))
if BACKEND not in sys.path:
    sys.path.insert(0, BACKEND)

from indicators import super_trend, ta_sma, ta_adx          # noqa: E402
from position import ExitRules                              # noqa: E402
from backtest_engine import run_backtest                    # noqa: E402
from signal_v3 import base_features, _er20_series, _st_dist_series  # noqa: E402

DATA_DIR = os.path.normpath(os.path.join(BACKEND, "backtest", "data"))
TF_SUFFIX = {"15m": "15m", "30m": "30m", "1H": "1H", "4h": "4H", "1d": "1D"}
ATR_RATIO_WINDOW = 96
CORR_WINDOW = 20

# base 特征名（顺序即列顺序）
BASE_FEATURES = [
    "dir", "atr_ratio", "gap_atr", "body_atr", "up_wick_atr", "low_wick_atr",
    "trend_age", "ret_10", "ret_30", "ma30_dist", "ma30_slope",
    "macd_hist_atr", "macd_hist_slope_atr", "price_hist_corr", "vol_ratio",
]
# v3 特征名（dict 键顺序即列顺序，追加在 base 之后）
V3_FEATURES = [
    "mom5", "atr_contract50", "st_dist_change", "close_ma30_atr",
    "flip50", "er20", "dist_base_ma", "adx_chg20", "er_chg20",
    "vol100", "st_dist_aux",
]
# 跨品种/跨周期上下文特征（实验 #8 新信息源：领先者状态 + 相对强弱 + 长周期位置）
CTX_FEATURES = [
    "ctx_btc_ret24", "ctx_btc_ret4d", "ctx_btc_dist_ma30", "ctx_btc_vol_ratio",
    "ctx_btc_er20", "ctx_rel_ret24", "ctx_eth_ret24", "ctx_ma_slope_4h",
]
FEATURE_NAMES = BASE_FEATURES + V3_FEATURES
FEATURE_SET = "base15+v3.1"
CTX_FEATURE_SET = "base15+v3.1+ctx.1"
# 池化模式追加第 27 列：品种编号（0=未指定/单品种）
POOLED_FEATURE_SET = "base15+v3.1+sym"
POOLED_CTX_FEATURE_SET = "base15+v3.1+ctx.1+sym"
SYMS_1H = ["SNDK", "INTC", "GOOGL", "NVDA", "SKHYNIX", "BTC", "ETH",
           "MU", "AMD", "CL", "TSLA", "AVGO", "SPCX"]
TF_SECONDS = {"15m": 900, "30m": 1800, "1H": 3600}
LEADERS = ("BTC", "ETH")          # 领先者：crypto 与风险资产共同参照

# BTC 1h 线上出场口径（43 服务器，2026-11-30 六年长样本验证保留的那套）
BTC_1H_EXIT = {"tp1_pct": 2.0, "tp1_ratio": 30.0, "sl_mode": "st",
               "trail_with_st": False}


def load_candles(symbol: str, tf: str) -> tuple[str, list[dict]]:
    """按 优先长样本 > 次新 顺序找本地数据文件。"""
    key = symbol.strip().upper()
    sfx = TF_SUFFIX.get(tf, tf)
    for name in (f"{key}_2020_2026_{sfx}.json", f"{key}_2025_2026_{sfx}.json",
                 f"{key}_2026_{sfx}.json"):
        path = os.path.join(DATA_DIR, name)
        if os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                return path, json.load(f)
    raise FileNotFoundError(f"{DATA_DIR} 下找不到 {key} {tf} 数据文件")


def _ema(vals: list, length: int) -> list:
    out = [None] * len(vals)
    start = next((i for i, v in enumerate(vals) if v is not None), None)
    if start is None or len(vals) - start < length:
        return out
    seed = sum(vals[start:start + length]) / length
    out[start + length - 1] = seed
    k = 2.0 / (length + 1)
    prev = seed
    for i in range(start + length, len(vals)):
        v = vals[i]
        if v is None:
            out[i] = prev
            continue
        prev = v * k + prev * (1 - k)
        out[i] = prev
    return out


def _macd_hist(closes: list[float]) -> list:
    e12 = _ema(closes, 12)
    e26 = _ema(closes, 26)
    line = [(a - b) if (a is not None and b is not None) else None
            for a, b in zip(e12, e26)]
    dea = _ema(line, 9)
    return [(a - b) if (a is not None and b is not None) else None
            for a, b in zip(line, dea)]


def _corr(a: list, b: list) -> float | None:
    n = len(a)
    if n < 3:
        return None
    ma_ = sum(a) / n
    mb_ = sum(b) / n
    sa = math.sqrt(sum((x - ma_) ** 2 for x in a))
    sb = math.sqrt(sum((x - mb_) ** 2 for x in b))
    if sa <= 0 or sb <= 0:
        return None
    return sum((a[i] - ma_) * (b[i] - mb_) for i in range(n)) / (sa * sb)


def make_exit_rules(cfg: dict) -> ExitRules:
    return ExitRules(
        enabled=True,
        tp1_pct=float(cfg.get("tp1_pct", 2.0)),
        tp1_ratio=float(cfg.get("tp1_ratio", 30.0)),
        move_sl_to_entry=bool(cfg.get("move_sl_to_entry", True)),
        sl_mode=str(cfg.get("sl_mode", "st")),
        sl_pct=float(cfg.get("sl_pct", 2.0)),   # sl_mode=st 时为死字段（与实盘一致）
        trail_with_st=bool(cfg.get("trail_with_st", False)),
    )


def prepare_ctx(leaders: dict[str, list[dict]], bar_sec: int) -> dict:
    """预计算领先者（BTC/ETH）的因果序列，供逐信号取上下文特征。"""
    bars_24 = 86400 // bar_sec
    bars_4d = 4 * 86400 // bar_sec
    out = {"bars_24": bars_24, "bars_4d": bars_4d}
    for sym, candles in leaders.items():
        c = [x["c"] for x in candles]
        ts = [x["ts"] for x in candles]
        st = super_trend([x["o"] for x in candles], [x["h"] for x in candles],
                         [x["l"] for x in candles], c,
                         periods=10, multiplier=3.0, change_atr=True)
        atr = st["atr"]
        out[sym] = {"ts": ts, "c": c, "ma30": ta_sma(c, 30),
                    "atr": atr, "er20": _er20_series(c)}
    return out


def _leader_feats(ctx: dict, sym_key: str, ts: int, own_ret24: float | None,
                  want_rel: bool) -> list:
    """单个领先者按时间对齐的因果特征；want_rel 时末位追加相对强弱。

    长度恒定：5 个基本特征（+1 相对强弱）——数据不足时返回等长 None，
    保证所有样本特征向量等长（None→NaN 由 LightGBM 处理）。
    """
    n_ret = 6 if want_rel else 5
    d = ctx.get(sym_key)
    if not d:
        return [None] * n_ret
    j = bisect.bisect_right(d["ts"], ts) - 1
    b24, b4d = ctx["bars_24"], ctx["bars_4d"]
    if j < b4d:
        return [None] * n_ret
    ret24 = d["c"][j] / d["c"][j - b24] - 1
    ret4d = d["c"][j] / d["c"][j - b4d] - 1
    ma = d["ma30"][j]
    base_atr = [x for x in d["atr"][max(0, j - 96):j] if x not in (None, 0)]
    mean_a = sum(base_atr) / len(base_atr) if base_atr else 0.0
    feats = [ret24, ret4d,
             (d["c"][j] / ma - 1) if ma else None,
             (d["atr"][j] / mean_a) if mean_a else None,
             d["er20"][j]]
    if want_rel:
        feats.append((own_ret24 - ret24) if own_ret24 is not None else None)
    return feats


def build_dataset(candles: list[dict], st_periods: int, st_multiplier: float,
                  exit_cfg: dict, fee_rate: float = 0.0005,
                  sym_id: int | None = None, tf: str = "1H",
                  leaders: dict[str, list[dict]] | None = None) -> dict:
    """生成 meta-labeling 数据集。

    sym_id 不为 None 时在特征末尾追加品种编号列（池化训练用，
    CatBoost 以 cat_features=[最后一列] 原生处理）。
    leaders 不为 None 时追加跨品种上下文特征（ctx_btc_* / ctx_eth_* /
    ctx_rel_ret24 / ctx_ma_slope_4h），前置条件：leaders 含 BTC/ETH 同 tf 数据。
    返回 {"samples": [...], "label_stats": {...}, "engine_summary": {...}}
    每个 sample: ts/i/type/feat(列表)/label/pnl_pct/exit_ts
    """
    n = len(candles)
    o = [c["o"] for c in candles]
    h = [c["h"] for c in candles]
    l = [c["l"] for c in candles]
    c = [c["c"] for c in candles]
    vols = [c.get("vol") or 0.0 for c in candles]

    # ── 信号 ST（线上参数）──
    st = super_trend(o, h, l, c, periods=st_periods,
                     multiplier=st_multiplier, change_atr=True)
    atr = st["atr"]
    flips = [f for f in st["flips"] if f["i"] < n and atr[f["i"]] not in (None, 0)]
    if len(flips) < 30:
        raise ValueError(f"翻转点太少（{len(flips)}），换更长样本或调 ST 参数")

    # ── 标签：全口径仿真一遍（无闸门，每个翻转都开仓 → 一翻转一交易）──
    engine = run_backtest(
        candles, {"periods": st_periods, "multiplier": st_multiplier},
        fee_rate=fee_rate, allow_short=True, exit_rules=make_exit_rules(exit_cfg))
    if "error" in engine:
        raise ValueError(f"回测引擎报错：{engine['error']}")
    pnl_by_ts = {t["entry_ts"]: t for t in engine["trades_list"]}

    # ── v3 特征序列（ST 10×3，线上 signal_v3 口径），一次预计算 ──
    aux = super_trend(o, h, l, c, periods=10, multiplier=3.0, change_atr=True)
    atr_aux = aux["atr"]
    atr_pct = [(atr_aux[k] / c[k] * 100.0) if (atr_aux[k] and c[k]) else 0.0
               for k in range(n)]
    flips_aux = sorted(f["i"] for f in aux["flips"])
    ma30 = ta_sma(c, 30)
    er20 = _er20_series(c)
    st_dist_aux = _st_dist_series(aux["trend"], aux["up"], aux["dn"], c, atr_aux)
    adx = ta_adx(h, l, c, 14)
    hist = _macd_hist(c)

    samples: list[dict] = []
    prev_i = None
    # 上下文特征前置计算（仅当传入 leaders）
    bar_sec = TF_SECONDS.get(tf, 3600)
    bars_24 = 86400 // bar_sec
    bars_per_4h = 14400 // bar_sec
    ctx = prepare_ctx(leaders, bar_sec) if leaders else None
    # 品种自身 4h 重采样 MA30 斜率序列（一次预计算）
    ma4_slope: list[float] | None = None
    if leaders:
        c4 = [c[k] for k in range(0, n, bars_per_4h)]
        ma4 = ta_sma(c4, 30)
        ma4_slope = [(ma4[k] / ma4[k - 10] - 1) * 100.0
                     if k >= 10 and ma4[k] and ma4[k - 10] else None
                     for k in range(len(ma4))]
    for f in flips:
        i, typ = f["i"], f["type"]
        trade = pnl_by_ts.get(candles[i]["ts"])
        if trade is None:          # 理论上不出现（无闸门时每个翻转都开仓）
            prev_i = i
            continue
        side = 1 if typ == "buy" else -1
        entry = c[i]
        a = atr[i]

        # base 特征（骨架同 ai_learn.py，ATR 归一到信号线 ATR）
        st_line = st["up"][i] if typ == "buy" else st["dn"][i]
        base_vals = [x for x in atr[max(0, i - ATR_RATIO_WINDOW):i]
                     if x not in (None, 0)]
        mean_a = sum(base_vals) / len(base_vals) if base_vals else 0.0
        age = (i - prev_i) if prev_i is not None else None
        hg = hist[i]
        hg3 = hist[i - 3] if i >= 3 else None
        ph_corr = _corr(c[i - CORR_WINDOW + 1:i + 1],
                        [x if x is not None else 0.0
                         for x in hist[i - CORR_WINDOW + 1:i + 1]]) \
            if i >= CORR_WINDOW else None
        vb = [x for x in vols[max(0, i - 20):i] if x and x > 0]
        m = ma30[i]
        m5 = ma30[i - 5] if i >= 5 and ma30[i - 5] else None
        base_vals_f = [
            float(side),                                       # dir
            (a / mean_a) if mean_a else None,                  # atr_ratio
            (abs(entry - st_line) / a) if (st_line is not None and a) else None,
            abs(entry - o[i]) / a,                             # body_atr
            (h[i] - max(o[i], entry)) / a,                     # up_wick_atr
            (min(o[i], entry) - l[i]) / a,                     # low_wick_atr
            float(age) if age is not None else None,           # trend_age
            entry / c[i - 10] - 1 if i >= 10 else None,        # ret_10
            entry / c[i - 30] - 1 if i >= 30 else None,        # ret_30
            (entry / m - 1) if m not in (None, 0) else None,   # ma30_dist
            (m / m5 - 1) if (m and m5) else None,              # ma30_slope
            hg / a if (hg is not None and a) else None,        # macd_hist_atr
            ((hg - hg3) / a) if (hg is not None and hg3 is not None and a) else None,
            ph_corr,                                           # price_hist_corr
            (vols[i] / (sum(vb) / len(vb))) if vb else None,   # vol_ratio
        ]

        # v3 特征（线上口径序列逐点取值）
        v3 = base_features(c, atr_aux, atr_pct, er20, st_dist_aux,
                           flips_aux, ma30, i, side)
        v3_f = []
        if v3:
            v3["dist_base_ma"] = ((entry - ma30[i]) / ma30[i] * 100.0) if ma30[i] else None
            v3["adx_chg20"] = (adx[i - 1] or 0) - (adx[max(0, i - 20)] or 0)
            v3["er_chg20"] = er20[i - 1] - er20[max(0, i - 20)]
            win = range(max(0, i - 100), i)
            med_list = sorted(atr_pct[k] for k in win if atr_pct[k] > 0)
            med = med_list[len(med_list) // 2] if med_list else 0.0
            v3["vol100"] = float(sum(1 for k in win if med > 0 and atr_pct[k] > 1.5 * med))
            v3["st_dist_aux"] = st_dist_aux[i]
            v3_f = [v3[k] for k in V3_FEATURES if k != "st_dist_aux"] + [st_dist_aux[i]]
        else:
            v3_f = [None] * len(V3_FEATURES)

        feat = [_sanitize(x) for x in base_vals_f] + [_sanitize(x) for x in v3_f]
        if ctx is not None:
            own_ret24 = (entry / c[i - bars_24] - 1) if i >= bars_24 else None
            ctx_f = _leader_feats(ctx, "BTC", candles[i]["ts"], own_ret24,
                                  want_rel=True)          # 5 + rel_ret24 = 6
            eth_f = _leader_feats(ctx, "ETH", candles[i]["ts"], own_ret24,
                                  want_rel=False)         # 5
            ctx_f.append(eth_f[0])                        # ctx_eth_ret24
            j4 = i // bars_per_4h
            slope4 = ma4_slope[j4] if (ma4_slope and j4 < len(ma4_slope)) else None
            ctx_f.append(slope4)                          # ctx_ma_slope_4h
            feat = feat + [_sanitize(x) for x in ctx_f]   # 共 8 个 ctx 特征
        # 核心（base+v3）必须完整；ctx 允许缺失（如 2025 前无 ETH 数据），
        # None 在 fit 时转 NaN 由 LightGBM 原生处理
        n_core = len(BASE_FEATURES) + len(V3_FEATURES)
        if all(x is not None for x in feat[:n_core]):
            if sym_id is not None:
                feat = feat + [float(sym_id)]
            samples.append({
                "ts": candles[i]["ts"], "i": i, "type": typ,
                "feat": feat,
                "label": 1 if trade["pnl_pct"] > 0 else 0,
                "pnl_pct": trade["pnl_pct"],
                "exit_ts": trade["exit_ts"],
            })
        prev_i = i

    if len(samples) < 50:
        raise ValueError(f"有效样本不足（{len(samples)}）")
    return {
        "samples": samples,
        "label_stats": {
            "n": len(samples),
            "win": sum(s["label"] for s in samples),
            "lose": len(samples) - sum(s["label"] for s in samples),
            "ret_sum_pct": round(sum(s["pnl_pct"] for s in samples), 2),
        },
        "engine_summary": {k: engine[k] for k in
                           ("return_pct", "max_dd_pct", "trades", "win_rate",
                            "profit_factor")},
    }


def _sanitize(v) -> float | None:
    if v is None:
        return None
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None
