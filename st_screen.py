# -*- coding: utf-8 -*-
"""st_screen.py — S1 特征普查：入场时刻可观测特征 vs 交易结果（独立脚本）。

背景：已证明翻转密度无法区分好坏单（5-6次密度桶反而最好 +27%/71%胜率）。
本脚本系统性普查"翻转那一刻"可观测的特征，看是否有任何特征与未来盈亏相关。
特征全部只用入场根收盘前的信息，无未来函数（4h 用已完成的上一根）。

特征（多头口径，空头对称）：
  F1 收盘决心   翻转根收盘在本根区间内的位置 (c-l)/(h-l)，越接近1=收在极值
  F2 翻转根力度  翻转根 (h-l)/ATR，相对波动尺度的振幅
  F3 量比       翻转根成交量 / 前50根中位量
  F4 4h同向     入场时刻已完成的 4h ST(11x6) 与交易方向是否一致
  F5 破区间     翻转根极值是否突破前100根极值（区间突破 vs 区间内翻转）
  F6 波动扩张   ATR(11)/ATR(44) > 1 = 波动正在扩张
  F7 ATR分位    翻转根 ATR 在前720根中的分位（与线上波动高潮闸门同口径）

输出：每个特征分桶 → n / 平均收益 / 累计 / 胜率 / 中位MFE，并分 IS/OOS 检验稳定性。
用法: py st_screen.py
"""
import os, sys, json, datetime as dt
from statistics import median

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "backend"))
sys.path.insert(0, os.path.join(HERE, "_sndk_dep"))
sys.path.insert(0, HERE)

import st_lab

P, M = 11, 6


def load_sym(sym, tf="1h"):
    path = os.path.join(st_lab.DATA_DIR, f"{sym}_2026_{tf}.json")
    if not os.path.exists(path):
        path = os.path.join(st_lab.DATA_DIR, f"{sym}_2025_2026_{tf}.json")
    with open(path, encoding="utf-8") as f:
        raw = json.load(f)
    bars = [dict(ts=int(b["ts"]), o=float(b["o"]), h=float(b["h"]),
                 l=float(b["l"]), c=float(b["c"]), vol=float(b.get("vol", 0)))
            for b in raw]
    bars.sort(key=lambda b: b["ts"])
    return bars


def atr_series_full(bars, p):
    return st_lab.atr_series(bars, p, "rma")


def st4h_trend(bars4, ts_i):
    """ts_i 时刻已完成的最后一根 4h 的 ST 趋势（桶号 = ts_i 所在桶 - 1，无未来函数）。"""
    bucket = ts_i // (4 * 3600 * 1000)
    j = next((k for k in range(len(bars4) - 1, -1, -1)
              if bars4[k]["ts"] // (4 * 3600 * 1000) < bucket), None)
    return None if j is None else T4[j]


def screen(sym="BTC", tf="1h", p=P, m=M):
    bars = load_sym(sym, tf)
    n = len(bars)
    is_end_ts = bars[int(n * st_lab.IS_FRAC)]["ts"]
    st0 = st_lab.modular_st(bars, p=p, m=m)
    atr11 = atr_series_full(bars, p)
    atr44 = atr_series_full(bars, 44)

    # 4h 重采样 + 4h ST
    m4 = {}
    for b in bars:
        k = b["ts"] // (4 * 3600 * 1000)
        if k not in m4:
            m4[k] = dict(ts=k * 4 * 3600 * 1000, o=b["o"], h=b["h"], l=b["l"], c=b["c"])
        else:
            d = m4[k]; d["h"] = max(d["h"], b["h"]); d["l"] = min(d["l"], b["l"]); d["c"] = b["c"]
    bars4 = [m4[k] for k in sorted(m4)]
    st4 = st_lab.modular_st(bars4, p=p, m=m)
    global T4
    T4 = st4["trend"]

    tr = st_lab.run_exit(bars, st0, st_lab.BASE_EXIT, atr=atr11)
    idx_by_ts = {b["ts"]: i for i, b in enumerate(bars)}

    rows = []
    for t in tr:
        i = idx_by_ts[t["ets"]]
        b = bars[i]
        long = t["side"] == "buy"
        rng = b["h"] - b["l"]
        conv = ((b["c"] - b["l"]) / rng if long else (b["h"] - b["c"]) / rng) if rng > 0 else 0.5
        feats = dict(
            F1决心=conv,
            F2力度=rng / atr11[i] if atr11[i] else 1.0,
            F3量比=(b["vol"] / median([bars[k]["vol"] for k in range(max(0, i - 50), i)]))
                if b["vol"] and i >= 50 else 1.0,
            F4同向=(st4h_trend(bars4, b["ts"]) == (1 if long else -1)),
            F5破区=((b["h"] > max(x["h"] for x in bars[max(0, i - 100):i])) if long
                 else (b["l"] < min(x["l"] for x in bars[max(0, i - 100):i])))
                 if i >= 100 else None,
            F6扩张=(atr11[i] / atr44[i] > 1.0) if atr44[i] else False,
            F7分位=_pct(atr11, i, 720),
        )
        rows.append(dict(t=t, feats=feats, oos=t["ets"] > is_end_ts))
    return rows, is_end_ts


def _pct(atr, i, w):
    seg = [x for x in atr[max(0, i - w + 1):i + 1] if x is not None]
    if not seg or atr[i] is None:
        return None
    return sum(1 for x in seg if x <= atr[i]) / len(seg)


def report(rows, is_end_ts):
    print(f"\n{'特征':<10s} {'桶':<8s} {'n':>4s} {'平均/笔':>8s} {'累计':>8s} {'胜率':>5s} "
          f"{'OOS平均':>8s} {'OOS_n':>6s}")
    for fname in ("F1决心", "F2力度", "F3量比", "F4同向", "F5破区", "F6扩张", "F7分位"):
        vals = [r["feats"][fname] for r in rows]
        vals_nn = [v for v in vals if v is not None]
        if isinstance(vals_nn[0] if vals_nn else 0, bool):
            groups = [(f"={'是'}", [r for r in rows if r["feats"][fname] is True]),
                      (f"={'否'}", [r for r in rows if r["feats"][fname] is False])]
        else:
            s = sorted(vals_nn)
            q1, q2 = s[len(s)//3], s[2*len(s)//3]
            groups = [("低", [r for r in rows if r["feats"][fname] is not None and r["feats"][fname] <= q1]),
                      ("中", [r for r in rows if r["feats"][fname] is not None and q1 < r["feats"][fname] <= q2]),
                      ("高", [r for r in rows if r["feats"][fname] is not None and r["feats"][fname] > q2])]
        for gname, g in groups:
            if not g:
                continue
            rets = [r["t"]["ret"] for r in g]
            oos = [r["t"]["ret"] for r in g if r["oos"]]
            eq = 1.0
            for r in rets:
                eq *= (1 + r)
            wins = sum(1 for r in rets if r > 0)
            mfes = [r["t"]["mfe"] for r in g]
            print(f"{fname:<10s} {gname:<8s} {len(g):>4d} {sum(rets)/len(rets)*100:>+7.2f}% "
                  f"{(eq-1)*100:>+7.1f}% {wins/len(rets)*100:>4.0f}% "
                  f"{(sum(oos)/len(oos)*100 if oos else 0):>+7.2f}% {len(oos):>6d}")


if __name__ == "__main__":
    rows, is_end_ts = screen("BTC")
    print(f"[数据] BTC 1h，{len(rows)} 笔（信号 11x6，线上出场），IS/OOS 分界 "
          f"{dt.datetime.fromtimestamp(is_end_ts/1000, dt.UTC):%Y-%m-%d}")
    report(rows, is_end_ts)
