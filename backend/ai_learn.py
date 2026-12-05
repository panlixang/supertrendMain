"""
AI 学习策略（v3 方案·试验一）：SuperTrend(10, 3.0) 翻转点质量预测。

问题定义：
  在每个 ST 翻转确认收盘点，回答「这笔仓先碰 TP1 还是先碰止损」。
  LightGBM 二分类，输出概率即 AI 置信度；前端把高概率翻转标为放行、低概率标为拦截。

口径（写死，不许漂移）：
  - ST 固定 10 × 3.0（不取任何寻优参数）
  - triple-barrier：TP=tp_pct%、SL=sl_pct%、期限=horizon 根；
    同一根同时碰 TP/SL 按止损计（保守）；期限内都没碰 → 按期末收益方向定标签
  - 特征只用翻转根 i 及之前的数据（无前视）；最后 horizon 根的翻转不进训练（没有未来可标注）
  - 训练/测试 = 时间序 70/30，阈值只在训练段上选，测试段只做最终裁判

本模块只用 lightgbm 原生 API（不依赖 scikit-learn），失败时接口返回明确提示而不是 500。
"""
import json
import math
import os
from typing import Optional

from fastapi import APIRouter
from pydantic import BaseModel

from indicators import super_trend, ta_sma
from router import _pattern_candles

router = APIRouter(prefix="/api/ai", tags=["ai-learn"])

ST_PERIODS = 10
ST_MULTIPLIER = 3.0
ATR_RATIO_WINDOW = 96      # atr_ratio 的基准窗口（15m 下 ≈ 1 天）
CORR_WINDOW = 20           # 价格 vs MACD 柱滚动相关窗口

HERE = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(HERE, "backtest", "data")
TF_SUFFIX = {"15m": "15m", "30m": "30m", "1h": "1H", "4h": "4H", "1d": "1D"}


def _sym_key(symbol: str) -> str:
    """BTC-USDT / BTC-USDT-SWAP / BTC-USD-SWAP → BTC。"""
    s = (symbol or "").strip().upper()
    for suf in ("-SWAP", "-USDT", "-USD"):
        if s.endswith(suf):
            s = s[: -len(suf)]
    return s or "BTC"


async def load_candles(symbol: str, base_tf: str, limit: int, source: str):
    """本地 6 年文件优先（source=local），否则/找不到回落 OKX REST。

    返回 (candles, source_used, note)。limit<=0 表示本地文件全量使用。
    """
    if source == "local":
        key = _sym_key(symbol)
        sfx = TF_SUFFIX.get(base_tf, base_tf)
        cands = [f"{key}_2020_2026_{sfx}.json", f"{key}_2025_2026_{sfx}.json",
                 f"{key}_2026_{sfx}.json"]
        # 泛匹配：QQQ_2024_2026_1H.json 这类非常规命名的本地文件
        try:
            for f in sorted(os.listdir(DATA_DIR)):
                if f.endswith(f"_{sfx}.json") and f.startswith(key) and f not in cands:
                    cands.append(f)
        except OSError:
            pass
        for name in cands:
            path = os.path.join(DATA_DIR, name)
            if os.path.exists(path):
                try:
                    with open(path, encoding="utf-8") as f:
                        cs = json.load(f)
                except Exception:
                    continue
                if limit and limit > 0:
                    cs = cs[-int(limit):]
                if cs:
                    note = (f"本地文件 {name}：{len(cs)} 根"
                            f"（{os.path.getsize(path) // 1024} KB）")
                    return cs, f"local:{name}", note
        return None, "local-miss", "本地长历史文件不存在，已回落 REST"

    cs = await _pattern_candles(symbol.strip().upper(), base_tf, max(int(limit), 300))
    return cs, "rest", f"OKX REST 最近 {len(cs)} 根"

FEATURE_NAMES = [
    "dir", "atr_ratio", "gap_atr", "body_atr", "up_wick_atr", "low_wick_atr",
    "trend_age", "ret_10", "ret_30", "ma30_dist", "ma30_slope",
    "macd_hist", "macd_hist_slope", "price_hist_corr", "vol_ratio",
]
FEATURE_CN = {
    "dir": "方向", "atr_ratio": "ATR分位", "gap_atr": "距ST线(ATR)",
    "body_atr": "实体(ATR)", "up_wick_atr": "上影(ATR)", "low_wick_atr": "下影(ATR)",
    "trend_age": "上段趋势年龄", "ret_10": "10根收益", "ret_30": "30根收益",
    "ma30_dist": "MA30偏离", "ma30_slope": "MA30斜率",
    "macd_hist": "MACD柱", "macd_hist_slope": "MACD柱斜率",
    "price_hist_corr": "价-柱相关性", "vol_ratio": "量比",
}

try:
    import lightgbm as lgb
    import numpy as np
    LGBM_OK = True
    _LGBM_ERR = ""
except ImportError as e:                       # noqa: F841
    LGBM_OK = False
    _LGBM_ERR = str(e)

# 进程内缓存最近一次训练结果（模型、翻转概率、摘要）
_CACHE: dict = {}


def _f(v):
    """JSON 安全的 float：None / NaN / inf → None。"""
    if v is None:
        return None
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def _ema(vals: list, length: int) -> list:
    """带前导 None 的 EMA：从首个有效值开始播种（与 Pine 的 na 处理一致）。"""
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


def _macd(closes: list[float]):
    e12 = _ema(closes, 12)
    e26 = _ema(closes, 26)
    line = [(a - b) if (a is not None and b is not None) else None
            for a, b in zip(e12, e26)]
    dea = _ema(line, 9)
    hist = [(a - b) if (a is not None and b is not None) else None
            for a, b in zip(line, dea)]
    return hist


def _corr(a: list, b: list) -> Optional[float]:
    n = len(a)
    if n < 3:
        return None
    ma_ = sum(a) / n
    mb_ = sum(b) / n
    sa = math.sqrt(sum((x - ma_) ** 2 for x in a))
    sb = math.sqrt(sum((x - mb_) ** 2 for x in b))
    if sa <= 0 or sb <= 0:
        return None
    cov = sum((a[i] - ma_) * (b[i] - mb_) for i in range(n))
    return cov / (sa * sb)


def _auc(p: list, y: list) -> Optional[float]:
    """Mann-Whitney U 统计量实现的 AUC（不依赖 sklearn）。"""
    pos = [x for x, yy in zip(p, y) if yy == 1]
    neg = [x for x, yy in zip(p, y) if yy == 0]
    if not pos or not neg:
        return None
    wins = ties = 0
    for xp in pos:
        for xn in neg:
            if xp > xn:
                wins += 1
            elif xp == xn:
                ties += 1
    return (wins + 0.5 * ties) / (len(pos) * len(neg))


def _pf(rets: list) -> Optional[float]:
    gains = sum(r for r in rets if r > 0)
    losses = -sum(r for r in rets if r < 0)
    if losses <= 0:
        return None if gains <= 0 else 99.0
    return round(gains / losses, 3)


@router.get("/model")
async def get_model():
    """最近一次训练的摘要 + 每个翻转点的 AI 概率（供前端着色）。"""
    if not _CACHE:
        return {"ok": False, "trained": False}
    return {"ok": True, "trained": True,
            "summary": {k: v for k, v in _CACHE.items() if k != "flips"},
            "flips": _CACHE.get("flips", [])}


class TrainIn(BaseModel):
    symbol: str = "BTC-USDT"
    base_tf: str = "15m"
    limit: int = 0            # 本地模式：0=用全量文件；REST 模式：拉取根数
    tp_pct: float = 0.5        # TP 距离 %
    sl_pct: float = 0.5        # SL 距离 %
    horizon: int = 24          # 判定窗口（根）
    fee_pct: float = 0.1       # 每笔往返手续费 %（计入每笔净收益）
    source: str = "local"      # local=本地 6 年文件（优先） / rest=OKX REST


@router.post("/train")
async def train(req: TrainIn):
    """拉 K 线 → ST(10,3) 翻转 → triple-barrier 标注 → LightGBM 训练 → 基线 vs AI 对比。"""
    if not LGBM_OK:
        return {"ok": False, "error": f"lightgbm 未安装：pip install lightgbm（{_LGBM_ERR}）"}

    candles, source_used, source_note = await load_candles(
        req.symbol, req.base_tf, req.limit, req.source)
    if not candles or len(candles) < 200:
        return {"ok": False,
                "error": f"K 线不足（{len(candles) if candles else 0} 根），无法训练：{source_note}"}

    opens = [c["o"] for c in candles]
    highs = [c["h"] for c in candles]
    lows = [c["l"] for c in candles]
    closes = [c["c"] for c in candles]
    vols = [c["vol"] for c in candles]
    n = len(candles)

    st = super_trend(opens, highs, lows, closes,
                     periods=ST_PERIODS, multiplier=ST_MULTIPLIER, change_atr=True)
    atr = st["atr"]
    up_plot, dn_plot = st["up_plot"], st["dn_plot"]
    flips = [f for f in st["flips"] if f["i"] < n and atr[f["i"]] not in (None, 0)]
    if len(flips) < 30:
        return {"ok": False,
                "error": f"翻转点太少（{len(flips)} 个），把 limit 调大或换更长周期"}

    ma30 = ta_sma(closes, 30)
    hist = _macd(closes)
    tp = req.tp_pct / 100.0
    sl = req.sl_pct / 100.0
    horizon = max(1, int(req.horizon))

    # ── 特征 + 标注 ──────────────────────────────────────────────
    rows, labels, rets, metas = [], [], [], []
    prev_i = None
    for f in flips:
        i, d = f["i"], (1.0 if f["type"] == "buy" else -1.0)
        entry = closes[i]
        a = atr[i]

        st_line = up_plot[i] if f["type"] == "buy" else dn_plot[i]
        base_vals = [x for x in atr[max(0, i - ATR_RATIO_WINDOW):i] if x not in (None, 0)]
        if base_vals:
            mean_ratio = sum(base_vals) / len(base_vals)
        atr_ratio = (a / mean_ratio) if mean_ratio else None

        gap_atr = abs(entry - st_line) / a if st_line is not None else None
        body_atr = abs(closes[i] - opens[i]) / a
        up_w = (highs[i] - max(opens[i], closes[i])) / a
        lo_w = (min(opens[i], closes[i]) - lows[i]) / a
        age = (i - prev_i) if prev_i is not None else None
        ret10 = closes[i] / closes[i - 10] - 1 if i >= 10 else None
        ret30 = closes[i] / closes[i - 30] - 1 if i >= 30 else None
        m = ma30[i]
        m5 = ma30[i - 5] if i >= 5 and ma30[i - 5] else None
        ma30_dist = (entry / m - 1) if m not in (None, 0) else None
        ma30_slope = (m / m5 - 1) if (m and m5) else None
        hg = hist[i]
        hg3 = hist[i - 3] if i >= 3 else None
        hist_slope = (hg - hg3) if (hg is not None and hg3 is not None) else None
        ph_corr = _corr(closes[i - CORR_WINDOW + 1:i + 1],
                        [x if x is not None else 0 for x in hist[i - CORR_WINDOW + 1:i + 1]]) \
            if i >= CORR_WINDOW else None
        vb = [x for x in vols[max(0, i - 20):i] if x and x > 0]
        vol_ratio = (vols[i] / (sum(vb) / len(vb))) if vb else None

        feats = [d, atr_ratio, gap_atr, body_atr, up_w, lo_w, age, ret10, ret30,
                 ma30_dist, ma30_slope, hg, hist_slope, ph_corr, vol_ratio]
        feats = [_f(x) for x in feats]
        if any(x is None for x in feats):
            prev_i = i
            continue

        # triple-barrier（i+1 起扫描，同一根同碰按止损计）；每笔收益扣手续费
        fee = req.fee_pct / 100.0
        label, ret, outcome = None, None, ""
        end = min(i + horizon, n - 1)
        tp_p = entry * (1 + tp) if d == 1 else entry * (1 - tp)
        sl_p = entry * (1 - sl) if d == 1 else entry * (1 + sl)
        for j in range(i + 1, end + 1):
            hit_tp = highs[j] >= tp_p if d == 1 else lows[j] <= tp_p
            hit_sl = lows[j] <= sl_p if d == 1 else highs[j] >= sl_p
            if hit_sl:                                   # 同根双碰保守记损
                label, ret, outcome = 0, -sl - fee, "sl"
                break
            if hit_tp:
                label, ret, outcome = 1, tp - fee, "tp"
                break
        if label is None:
            r = d * (closes[end] / entry - 1) - fee
            label, ret, outcome = (1 if r > 0 else 0), r, "timeout"

        rows.append(feats)
        labels.append(label)
        rets.append(ret)
        metas.append({"ts": candles[i]["ts"], "type": f["type"], "i": i,
                      "outcome": outcome, "ret": round(ret, 6)})
        prev_i = i

    # 最后 horizon 根内的翻转没有完整未来 → 剔除
    cut_ts = candles[-1]["ts"]
    usable = [k for k, m in enumerate(metas)
              if m["i"] + horizon < n]
    if len(usable) < 30:
        return {"ok": False, "error": f"可标注样本不足（{len(usable)} 个）"}

    X = [rows[k] for k in usable]
    y = [labels[k] for k in usable]
    R = [rets[k] for k in usable]
    M = [metas[k] for k in usable]

    # ── 时间序 70/30 ────────────────────────────────────────────
    split = int(len(X) * 0.7)
    if split < 20 or len(X) - split < 10:
        return {"ok": False, "error": f"样本太少无法切分（共 {len(X)}）"}
    Xtr, ytr, Rtr, Mtr = X[:split], y[:split], R[:split], M[:split]
    Xte, yte, Rte, Mte = X[split:], y[split:], R[split:], M[split:]

    model = lgb.train(
        {"objective": "binary", "metric": ["binary_logloss", "auc"],
         "learning_rate": 0.05, "num_leaves": 31, "min_child_samples": 15,
         "feature_fraction": 0.8, "bagging_fraction": 0.8, "bagging_freq": 1,
         "seed": 42, "verbose": -1},
        lgb.Dataset(np.array(Xtr, dtype=float), label=np.array(ytr, dtype=float)),
        num_boost_round=300,
    )
    ptr = model.predict(np.array(Xtr, dtype=float))
    pte = model.predict(np.array(Xte, dtype=float))

    # ── 阈值只在训练段选（最大 PF，且过闸单数 ≥ 训练段 30% 且 ≥10 笔） ──
    def metrics_at(ps, ys, rs, thr):
        idx = [k for k in range(len(ys)) if ps[k] >= thr]
        n_ = len(idx)
        wr = round(sum(1 for k in idx if ys[k] == 1) / n_, 3) if n_ else None
        pf = _pf([rs[k] for k in idx]) if n_ else None
        tot = round(sum(rs[k] for k in idx) * 100, 2) if n_ else None   # 累计收益 %
        return {"threshold": thr, "n": n_, "win_rate": wr, "pf": pf, "ret_sum_pct": tot}

    min_n = max(10, int(len(ytr) * 0.3))
    best_thr, best_pf = 0.5, -1.0
    thr = 0.50
    while thr <= 0.90:
        idx = [k for k in range(len(ytr)) if ptr[k] >= thr]
        if len(idx) >= min_n:
            pf = _pf([Rtr[k] for k in idx]) or 0
            if pf > best_pf:
                best_pf, best_thr = pf, round(thr, 2)
        thr += 0.05

    thr_table = [metrics_at(pte, yte, Rte, round(t, 2))
                 for t in [0.50, 0.55, 0.60, 0.65, 0.70, 0.75, 0.80]]

    base_test = {"n": len(yte),
                 "win_rate": round(sum(yte) / len(yte), 3),
                 "pf": _pf(Rte),
                 "ret_sum_pct": round(sum(Rte) * 100, 2)}
    ai_test = metrics_at(pte, yte, Rte, best_thr)
    acc = round(sum(1 for k in range(len(yte)) if (pte[k] >= 0.5) == (yte[k] == 1)) / len(yte), 3)
    auc = _auc(list(pte), yte)
    auc = round(auc, 3) if auc is not None else None

    imp = model.feature_importance(importance_type="gain")
    tot_gain = float(imp.sum()) or 1.0
    importance = sorted(
        [{"name": FEATURE_NAMES[j], "cn": FEATURE_CN.get(FEATURE_NAMES[j], ""),
          "gain": round(float(imp[j]) / tot_gain, 4)}
         for j in range(len(FEATURE_NAMES))],
        key=lambda x: -x["gain"])

    flips_out = [{**m, "phase": "train" if k < split else "test",
                  "p": round(float(ptr[k] if k < split else pte[k - split]), 4)}
                 for k, m in enumerate(M)]
    label_stats = {
        "tp": sum(1 for m in metas if m["outcome"] == "tp"),
        "sl": sum(1 for m in metas if m["outcome"] == "sl"),
        "timeout": sum(1 for m in metas if m["outcome"] == "timeout"),
    }

    _CACHE.clear()
    _CACHE.update({
        "symbol": req.symbol, "base_tf": req.base_tf,
        "source": source_used, "source_note": source_note,
        "data_start": candles[0]["ts"], "data_end": candles[-1]["ts"],
        "st_params": {"periods": ST_PERIODS, "multiplier": ST_MULTIPLIER},
        "tp_pct": req.tp_pct, "sl_pct": req.sl_pct, "horizon": horizon,
        "n_flips": len(M), "n_train": len(ytr), "n_test": len(yte),
        "label_stats": label_stats,
        "accuracy": acc, "auc": auc,
        "chosen_threshold": best_thr,
        "baseline_test": base_test, "ai_test": ai_test,
        "threshold_table": thr_table,
        "feature_importance": importance,
        "trained_at": __import__("time").strftime("%Y-%m-%d %H:%M:%S"),
        "flips": flips_out,
    })
    return {"ok": True, **{k: v for k, v in _CACHE.items() if k != "flips"},
            "flips": flips_out}
