# -*- coding: utf-8 -*-
"""st_layers.py — 四层策略结构逐层测试（独立只读脚本，不改现有代码）。

层级设计（用户 2026-12-01）：
  L1 市场环境：ER20 / Choppiness14 / ADX14(+DMI)
  L2 波动率：ATR分位(现有闸门) / Bollinger Band Width 分位
  L3 方向入场：Donchian 突破 / KAMA 方向 / 回踩
  L4 风险控制：ATR 止损口径 / Ulcer Index 仓位与回撤

统一口径：翻转即平旧仓 + 条件开新（st_flipclose.run_flipclose 语义）。
标的：43 在线 7 个 + 47 A/B 6 个（已下线的 AVGO/GOOGL/CL/BTC/ETH 不纳入）。
统计：Δ全/ΔOOS、IS/OOS 双升品种数、笔数变化。IS/OOS=70/30。

用法: py st_layers.py
"""
import os, sys, math, datetime as dt

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "backend"))
sys.path.insert(0, HERE)

import pandas as pd
from skhynix_pattern_opt import st_of, simulate, score
from st_multi import load_sym
from st_flipclose import LIVE43, IS_FRAC
from skhynix_pattern_opt import pct_rank_cached

OFFLINE = {"AVGO", "GOOGL", "CL", "BTC", "ETH"}   # 2026-12-01 用户已暂时下线

# 47 A/B 在线档（sym, tf, p, m, gate, tp1, ratio, sl_mode, sl_pct, trail）
AB47 = [
    ("NVDA", "1h",  12, 4.0, (480, 0.85), 2.0, 50.0, "st",  2.0, True),
    ("MU",   "30m", 12, 5.0, (480, 0.85), 1.5, 50.0, "st",  2.0, True),
    ("SNDK", "15m", 20, 6.0, (960, 0.90), 2.0, 50.0, "st",  2.0, True),
    ("INTC", "15m", 12, 4.0, (480, 0.85), 3.0, 50.0, "st",  2.0, True),
    ("TSLA", "1h",  12, 3.0, (480, 0.90), 3.0, 50.0, "pct", 1.5, True),
    ("AMD",  "1h",  12, 4.0, (720, 0.95), 3.0, 50.0, "st",  2.0, True),
]
ALL = [(("43",) + r) for r in LIVE43 if r[0] not in OFFLINE] + \
      [(("47",) + r) for r in AB47 if r[0] not in OFFLINE]


# ── 指标 ──────────────────────────────────────────────────────
def er_series(c, n=20):
    out = [None] * len(c)
    for i in range(n, len(c)):
        net = abs(c[i] - c[i - n])
        path = sum(abs(c[j] - c[j - 1]) for j in range(i - n + 1, i + 1))
        out[i] = net / path if path > 0 else 0.0
    return out


def chop_series(bars, n=14):
    out = [None] * len(bars)
    h = [b["h"] for b in bars]; l = [b["l"] for b in bars]; c = [b["c"] for b in bars]
    tr = [h[0] - l[0]]
    for i in range(1, len(bars)):
        tr.append(max(h[i] - l[i], abs(h[i] - c[i - 1]), abs(l[i] - c[i - 1])))
    for i in range(n - 1, len(bars)):
        hh = max(h[i - n + 1:i + 1]); ll = min(l[i - n + 1:i + 1])
        rng = hh - ll
        out[i] = 100 * math.log10(sum(tr[i - n + 1:i + 1]) / rng) / math.log10(n) if rng > 0 else 0.0
    return out


def adx_series(bars, n=14):
    h = [b["h"] for b in bars]; l = [b["l"] for b in bars]; c = [b["c"] for b in bars]
    m = len(bars)
    tr = [0.0] * m; pdm = [0.0] * m; mdm = [0.0] * m
    for i in range(1, m):
        tr[i] = max(h[i] - l[i], abs(h[i] - c[i - 1]), abs(l[i] - c[i - 1]))
        up = h[i] - h[i - 1]; dn = l[i - 1] - l[i]
        pdm[i] = up if (up > dn and up > 0) else 0.0
        mdm[i] = dn if (dn > up and dn > 0) else 0.0
    adx = [None] * m
    if m < 2 * n:
        return adx
    atr = sum(tr[1:n + 1]); pp = sum(pdm[1:n + 1]); mm = sum(mdm[1:n + 1])
    dxs = []
    for i in range(n + 1, m):
        atr = atr - atr / n + tr[i]; pp = pp - pp / n + pdm[i]; mm = mm - mm / n + mdm[i]
        dx = 100 * abs(pp - mm) / (pp + mm) if (pp + mm) else 0.0
        dxs.append(dx)
        if len(dxs) == n:
            adx[i] = sum(dxs) / n
            dxs.pop(0)
    return adx


def pct_rank(vals, window):
    s = pd.Series(vals, dtype="float64")
    return s.rolling(window, min_periods=min(window, 200)).rank(pct=True).tolist()


def bbw_series(bars, n=20, k=2.0):
    c = [b["c"] for b in bars]
    s = pd.Series(c)
    mid = s.rolling(n).mean(); sd = s.rolling(n).std(ddof=0)
    return ((mid + k * sd) - (mid - k * sd)).tolist()


def donchian_series(bars, n=20):
    h = [b["h"] for b in bars]; l = [b["l"] for b in bars]
    sh = pd.Series(h).shift(1).rolling(n).max()
    sl = pd.Series(l).shift(1).rolling(n).min()
    return sh.tolist(), sl.tolist()


def kama_series(bars, n=10, fast=2, slow=30):
    c = [b["c"] for b in bars]
    out = [None] * len(c)
    if len(c) < n + 1:
        return out
    out[n - 1] = c[n - 1]
    scf = 2.0 / (fast + 1) - 2.0 / (slow + 1)
    for i in range(n, len(c)):
        noise = sum(abs(c[j] - c[j - 1]) for j in range(i - n + 1, i + 1))
        eff = abs(c[i] - c[i - n]) / noise if noise > 0 else 0.0
        sc = (eff * scf + 2.0 / (slow + 1)) ** 2
        out[i] = out[i - 1] + sc * (c[i] - out[i - 1])
    return out


def ulcer_series(bars, n=50):
    c = [b["c"] for b in bars]
    s = pd.Series(c)
    peak = s.rolling(n, min_periods=min(n, 200)).max()
    dd2 = ((c - peak) / peak) ** 2
    return pd.Series(dd2).rolling(n, min_periods=min(n, 200)).mean().pow(0.5).tolist()


def atr_series(bars, p):
    h = [b["h"] for b in bars]; l = [b["l"] for b in bars]; c = [b["c"] for b in bars]
    tr = [max(h[i] - l[i], abs(h[i] - c[i - 1]), abs(l[i] - c[i - 1])) if i else h[0] - l[0]
          for i in range(len(bars))]
    return pd.Series(tr).ewm(alpha=1.0 / p, adjust=False).mean().tolist()


# ── 带 mask 的入场（正确语义） ─────────────────────────────────
def run_masked(bars, st, p, cfg, mask, gate=None):
    flips = sorted(st["flips"], key=lambda f: f["i"])
    n = len(bars)
    trades = []
    pending = None
    pct_rank_gate = None
    if gate:
        w, _thr = gate
        w = min(w, max(200, n // 3))
        pct_rank_gate = pct_rank_cached(bars, p, w)
    for f in flips:
        i = f["i"]
        if i is None or i >= n or i < 50:
            continue
        if pending:
            r, _, _ = simulate(pending[0], pending[1], max(i, pending[1] + 1), bars, st, cfg)
            trades.append(dict(side=pending[0], ret=r, ets=bars[pending[1]]["ts"]))
            pending = None
        if gate and pct_rank_gate[i] is not None and pct_rank_gate[i] >= gate[1]:
            continue
        if mask is not None and not mask[i]:
            continue
        pending = (f["type"], i)
    if pending:
        r, _, _ = simulate(pending[0], pending[1], n - 1, bars, st, cfg)
        trades.append(dict(side=pending[0], ret=r, ets=bars[pending[1]]["ts"]))
    return trades


def cmp_layer(title, variants):
    """variants: [(name, builder(bars,p)->mask)]，mask=None 表示基线。"""
    print("\n" + "=" * 108)
    print(title)
    print("=" * 108)
    print(f"{'变体':<30s} {'Δ全中位':>9s} {'ΔOOS中位':>10s} {'双升':>6s} {'双降':>6s} {'笔数比':>8s} {'逐品种Δ全':>10s}")
    for variant in variants:
        name, builder = variant[0], variant[1]
        no_gate = len(variant) > 2 and variant[2]   # ATR 替代闸门：对照组也关掉线上闸门
        deltas = []; doos = []; ratios = []
        for src, sym, tf, p, m, gate, tp1, ratio, slm, slp, trail in ALL:
            if no_gate:
                gate = None
            bars = load_sym(sym, tf)
            n = len(bars)
            is_end = bars[int(n * IS_FRAC)]["ts"]
            st = st_of(bars, p, m)
            cfg = dict(tp1_pct=tp1, tp1_ratio=ratio, sl_pct=slp, sl_mode=slm,
                       move_sl_to_entry=True, trail_with_st=trail)
            base = run_masked(bars, st, p, cfg, None, gate)
            mask = builder(bars, p, m)
            new = run_masked(bars, st, p, cfg, mask, gate)
            sb, sn = score(base), score(new)
            ob = score([t for t in base if t["ets"] > is_end])
            on = score([t for t in new if t["ets"] > is_end])
            ib = score([t for t in base if t["ets"] <= is_end])
            inn = score([t for t in new if t["ets"] <= is_end])
            deltas.append(sn["total"] - sb["total"])
            doos.append(on["total"] - ob["total"])
            ratios.append(sn["n"] / sb["n"] if sb["n"] else 1.0)
            globals().setdefault("_DETAIL", []).append((name, f"{src}:{sym}", sb["total"], sn["total"], ob["total"], on["total"]))
        med = lambda v: sorted(v)[len(v) // 2]
        up = sum(1 for a, b in zip(deltas, doos) if a > 0 and b > 0)
        dn = sum(1 for a, b in zip(deltas, doos) if a < 0 and b < 0)
        print(f"{name:<30s} {med(deltas):>+8.1f}% {med(doos):>+9.1f}% {up:>4d}/13 {dn:>4d}/13 {med(ratios):>7.2f} "
              f"{' '.join(f'{x:+.0f}' for x in deltas[:7])}")


def main():
    print(f"在线配置 {len(ALL)} 个（43:7 + 47:6），正确语义，IS/OOS=70/30")

    # ── L1 市场环境 ──
    variants = [("基线（线上闸门保留）", lambda b, p, m: None)]
    for t in (0.10, 0.15, 0.20, 0.25, 0.30):
        variants.append((f"L1 ER20>={t:.2f}",
                         lambda b, p, m, t=t: [v is None or v >= t for v in er_series([x["c"] for x in b], 20)]))
    for t in (50, 55, 61.8):
        variants.append((f"L1 CHOP14<={t}",
                         lambda b, p, m, t=t: [v is None or v <= t for v in chop_series(b, 14)]))
    for t in (15, 20, 25, 30):
        variants.append((f"L1 ADX14>={t}",
                         lambda b, p, m, t=t: [v is None or v >= t for v in adx_series(b, 14)]))
    cmp_layer("L1 市场环境过滤（ER / Choppiness / ADX）", variants)

    # ── L2 波动率 ──
    variants = [("基线（沿用线上闸门）", lambda b, p, m: None)]
    for t in (0.85, 0.90, 0.95):
        variants.append((f"L2 ATR分位<{t:.2f}（替代线上闸门）",
                         lambda b, p, m, t=t: [v is None or v < t for v in pct_rank(atr_series(b, p), 240)], True))
    for lo in (0.10, 0.20):
        variants.append((f"L2 ATR分位>{lo:.2f}（避极低波动）",
                         lambda b, p, m, lo=lo: [v is None or v > lo for v in pct_rank(atr_series(b, p), 240)], True))
    for t in (0.85, 0.90, 0.95):
        variants.append((f"L2 BBW分位<{t:.2f}",
                         lambda b, p, m, t=t: [v is None or v < t for v in pct_rank(bbw_series(b), 240)]))
    for lo in (0.10, 0.20):
        variants.append((f"L2 BBW分位>{lo:.2f}（避挤压）",
                         lambda b, p, m, lo=lo: [v is None or v > lo for v in pct_rank(bbw_series(b), 240)]))
    cmp_layer("L2 波动率过滤（ATR分位 / BBW 分位）", variants)

    # ── L3 方向与入场 ──
    variants = [("基线（仅ST）", lambda b, p, m: None)]
    for n in (20, 55):
        def make_donch(n):
            def f(b, p, m):
                hi, lo = donchian_series(b, n)
                st = st_of(b, p, m)
                direction = {f["i"]: f["type"] for f in st["flips"] if f["i"] is not None}
                out = []
                for i in range(len(b)):
                    if i not in direction:
                        out.append(True)
                    elif direction[i] == "buy":
                        out.append(hi[i] is None or b[i]["c"] >= hi[i])
                    else:
                        out.append(lo[i] is None or b[i]["c"] <= lo[i])
                return out
            return f
        variants.append((f"L3 Donchian{n}突破确认", make_donch(n)))
    for n, fast, slow in ((10, 2, 30), (20, 2, 30)):
        def make_kama(n, fast, slow):
            def f(b, p, m):
                k = kama_series(b, n, fast, slow)
                st = st_of(b, p, m)
                direction = {f["i"]: f["type"] for f in st["flips"] if f["i"] is not None}
                out = []
                for i in range(len(b)):
                    if i not in direction or k[i] is None:
                        out.append(True)
                    elif direction[i] == "buy":
                        out.append(b[i]["c"] > k[i])
                    else:
                        out.append(b[i]["c"] < k[i])
                return out
            return f
        variants.append((f"L3 KAMA{n}方向一致", make_kama(n, fast, slow)))
    cmp_layer("L3 趋势方向与入场（Donchian / KAMA）", variants)

    # ── L4 风险控制（止损口径 + Ulcer） ──
    # 止损口径：用 cfg 替换（不通过 mask），单独写对比
    print("\n" + "=" * 108)
    print("L4 风险控制 — ATR/固定止损口径（正确语义；cfg 中仅替换 sl）")
    print("=" * 108)
    print(f"{'止损变体':<24s} {'Δ全中位':>9s} {'ΔOOS中位':>10s} {'双升':>6s} {'双降':>6s}")
    for label, slm, slp in (("st（线上）", "st", 2.0), ("pct 1.5%", "pct", 1.5),
                            ("pct 2%", "pct", 2.0), ("pct 3%", "pct", 3.0), ("pct 5%", "pct", 5.0)):
        ds = []; dos = []
        for src, sym, tf, p, m, gate, tp1, ratio, _slm, _slp, trail in ALL:
            bars = load_sym(sym, tf); n = len(bars)
            is_end = bars[int(n * IS_FRAC)]["ts"]
            st = st_of(bars, p, m)
            base_cfg = dict(tp1_pct=tp1, tp1_ratio=ratio, sl_pct=_slp, sl_mode=_slm,
                            move_sl_to_entry=True, trail_with_st=trail)
            new_cfg = dict(base_cfg, sl_mode=slm, sl_pct=slp)
            b0 = run_masked(bars, st, p, base_cfg, None, gate)
            b1 = run_masked(bars, st, p, new_cfg, None, gate)
            ds.append(score(b1)["total"] - score(b0)["total"])
            dos.append(score([t for t in b1 if t["ets"] > is_end])["total"]
                       - score([t for t in b0 if t["ets"] > is_end])["total"])
        med = lambda v: sorted(v)[len(v) // 2]
        up = sum(1 for a, b in zip(ds, dos) if a > 0 and b > 0)
        dn = sum(1 for a, b in zip(ds, dos) if a < 0 and b < 0)
        print(f"{label:<24s} {med(ds):>+8.1f}% {med(dos):>+9.1f}% {up:>4d}/13 {dn:>4d}/13")

    variants = [("基线（无UI过滤）", lambda b, p, m: None)]
    for t in (0.70, 0.85, 0.95):
        variants.append((f"L4 Ulcer50分位<{t:.2f}",
                         lambda b, p, m, t=t: [v is None or v < t for v in pct_rank(ulcer_series(b), 240)]))
    cmp_layer("L4 Ulcer Index 回撤环境过滤", variants)

    # ── 组合层 ──
    print("\n" + "=" * 108)
    print("组合：L1(ER>=0.15 + CHOP<=55 + ADX>=20) + L2(ATR分位<0.95) + L3(Donchian20)")
    print("=" * 108)
    print(f"{'配置':<14s} {'基线全/OOS/n':>24s} {'组合全/OOS/n':>24s} {'Δ全':>9s} {'ΔOOS':>9s}")
    for src, sym, tf, p, m, gate, tp1, ratio, slm, slp, trail in ALL:
        bars = load_sym(sym, tf); n = len(bars)
        is_end = bars[int(n * IS_FRAC)]["ts"]
        st = st_of(bars, p, m)
        cfg = dict(tp1_pct=tp1, tp1_ratio=ratio, sl_pct=slp, sl_mode=slm,
                   move_sl_to_entry=True, trail_with_st=trail)
        er = er_series([x["c"] for x in bars], 20)
        ch = chop_series(bars, 14); ad = adx_series(bars, 14)
        ap = pct_rank(atr_series(bars, p), 240)
        dh, dl = donchian_series(bars, 20)
        direction = {f["i"]: f["type"] for f in st["flips"] if f["i"] is not None}
        mask = []
        for i in range(len(bars)):
            ok = ((er[i] is None or er[i] >= 0.15) and (ch[i] is None or ch[i] <= 55)
                  and (ad[i] is None or ad[i] >= 20) and (ap[i] is None or ap[i] < 0.95))
            d = direction.get(i)
            if d == "buy":
                ok = ok and (dh[i] is None or bars[i]["c"] >= dh[i])
            elif d == "sell":
                ok = ok and (dl[i] is None or bars[i]["c"] <= dl[i])
            mask.append(ok)
        b0 = run_masked(bars, st, p, cfg, None, gate)
        b1 = run_masked(bars, st, p, cfg, mask, gate)
        s0, s1 = score(b0), score(b1)
        o0 = score([t for t in b0 if t["ets"] > is_end])
        o1 = score([t for t in b1 if t["ets"] > is_end])
        print(f"{src}:{sym:<8s} {s0['total']:>+9.1f}/{o0['total']:>+7.1f}% n{s0['n']:>3d} "
              f"{s1['total']:>+9.1f}/{o1['total']:>+7.1f}% n{s1['n']:>3d} "
              f"{s1['total']-s0['total']:>+8.1f} {o1['total']-o0['total']:>+8.1f}")


if __name__ == "__main__":
    main()
