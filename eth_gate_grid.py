# -*- coding: utf-8 -*-
"""
ETH 波动高潮闸门参数网格验证（需在有外网的机器上运行，后端依赖已装好）。

用法:
    cd backend
    py ../eth_gate_grid.py            # 或 py eth_gate_grid.py（若放在 backend 下）

流程:
    1. 通过后端 history.fetch_candles 拉取 ETH-USDT-SWAP 的 1h / 4h 历史
    2. ST 11×6 固定，网格: ATR 分位窗口 × 阈值（1h: 720/1440/2160/8760 × 0.90/0.95
       ; 4h: 360/720/2190 × 0.90）
    3. 输出全样本 + 分年 + 2026YTD，给出推荐参数

口径与 BTC 研究一致: always-in 逐翻转跟随、决策收盘确认下根生效、0.1% 手续费/换仓、
raw ATR(11) 在含自身的 window 根内的分位（pandas rolling.rank(pct=True)）。
"""
import sys, os
import numpy as np
import pandas as pd

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(_HERE, "backend"))   # backend 模块（history）
sys.path.insert(0, _HERE)                            # 根目录 vol_filter_st116

import history                                        # noqa: E402
from vol_filter_st116 import compute_st               # noqa: E402

FEE = 0.001
PERIOD, MULT = 11, 6.0
GRIDS = {
    "1h": (720, 1440, 2160, 8760),
    "4h": (360, 720, 2190),
}


def fetch_df(sym, tf, limit):
    kl = history.fetch_candles(tf, limit, sym)
    df = pd.DataFrame([{"ts": c.ts, "o": c.o, "h": c.h, "l": c.l, "c": c.c} for c in (kl or [])])
    df["dt"] = pd.to_datetime(df["ts"], unit="ms")
    df = df.drop_duplicates("ts").sort_values("ts").reset_index(drop=True)
    return df


def grid_for_tf(df, tf):
    atr, trend = compute_st(df, PERIOD, MULT)
    close = df["c"].values
    n = len(df)
    flip = np.zeros(n, int); flip[1:] = (trend[1:] != trend[:-1]).astype(int)
    flip_idx = np.where(flip == 1)[0]
    years = df["dt"].dt.year.values
    if n < 4000:
        print(f"  ! {tf} 仅 {n} 根K线，历史太短，窗口结果不可信（建议先在面板/采集端补历史）")
    print(f"\n== ETH {tf}  bars={n}  {df['dt'].iloc[0].date()} ~ {df['dt'].iloc[-1].date()}  flips={len(flip_idx)}")

    def strat_of(fp, warm):
        pos_eff = np.concatenate([[0.0], fp[:-1]])
        r = pd.Series(close).pct_change().fillna(0).values
        changed = np.diff(np.concatenate([[0.0], pos_eff])) != 0
        st = pos_eff * r
        st[changed & (np.arange(n) >= warm)] -= FEE
        return st[warm:]

    def yearly(st, warm):
        s = pd.Series(st); yy = years[warm:]
        return [((1 + s[yy == y]).prod() - 1) * 100 for y in sorted(set(yy))]

    t0 = int(df.index[df["dt"] >= "2026-01-01"][0]) if (df["dt"] >= "2026-01-01").any() else 0
    base = strat_of(trend.astype(float), 200)
    ys = yearly(base, 200)
    tot = (1 + base).prod() - 1
    print(f"  基线: total={tot:.1%}  分年: " + " ".join(f"{x:+7.1f}" for x in ys))

    for window in GRIDS[tf]:
        pct = pd.Series(atr).rolling(window).rank(pct=True).values
        warm = int(np.where(~np.isnan(pct))[0][0])
        warm = max(warm, 200)
        for thr in ((0.90, 0.95) if tf == "1h" else (0.90,)):
            cur = trend[0]; fp = np.empty(n); nb = 0
            for i in range(n):
                if flip[i] == 1 and not np.isnan(pct[i]) and pct[i] < thr:
                    cur = trend[i]
                elif flip[i] == 1 and not np.isnan(pct[i]) and pct[i] >= thr:
                    nb += 1
                fp[i] = cur
            st = strat_of(fp, warm)
            ys = yearly(st, warm)
            tot = (1 + st).prod() - 1
            dd = (pd.Series(1 + st).cumprod() / pd.Series(1 + st).cumprod().cummax() - 1).min()
            yr_span = (df["dt"].iloc[-1] - df["dt"].iloc[warm]).days / 365
            g26 = strat_of(fp, t0) if t0 else None
            y26 = ((1 + pd.Series(g26)).prod() - 1) * 100 if t0 else float("nan")
            print(f"  gate {window:>5d}x{thr:.2f}: total={tot:>9.1%} maxDD={dd:>7.1%} "
                  f"年拦截={nb / max(yr_span, 0.1):.1f}次 2026YTD={y26:+.1f}%  分年: "
                  + " ".join(f"{x:+7.1f}" for x in ys))


if __name__ == "__main__":
    sym = "ETH-USDT-SWAP"
    for tf, need in (("1h", 9000), ("4h", 2600)):
        try:
            df = fetch_df(sym, tf, need)
        except Exception as e:
            print(f"! {tf} 拉取失败: {e}")
            continue
        grid_for_tf(df, tf)
    print("\n建议: 选『逐年都不差于基线、且非网格孤峰』的窗口；ETH 大概率与 BTC 同周期同结论")
    print("     （1h→1440~2160×0.90 起步；4h→2190×0.90），但必须以本脚本输出为准。")
