# -*- coding: utf-8 -*-
"""NVDA 形态识别页三阶段重寻优 · close_only 口径（2026-12-07）。

与 E:/tmp/btc_opt_closeonly.py（12-07 BTC/ETH 1h 重寻优）完全同口径：
  - 引擎：backend/backtest_engine.run_backtest(flip_mode="close_only")
    （= NVDA 43 线上现行 flip_mode；旧 scheduledOpt 单方向模拟器已作废）
  - 信号：ST(periods, mult) 翻转，信号根收盘入场
  - 出场：TP1 平 ratio% + move_sl_to_entry 保本 + trail_with_st；sl_mode=st/pct
  - 翻转处理：close_only —— 翻转只平旧仓，下一次翻转才开新仓
  - 波动高潮闸门：翻转根 ATR(periods) 在含自身 window 根内分位 >= 阈值 → 不开仓
    （与 pattern_trade.atr_percentile_at 同口径）
  - 手续费 fee_rate=0.0005（往返 0.1%）
  - IS/OOS = 70/30；硬约束 PF_oos>1 & IS>0 & OOS n>=8 & 全样本 n>=15 & dd<=15%
  - 排序：达标优先 → 全样本收益 → OOS

数据：backend/backtest/data/NVDA_2026_{15m,30m,1H}.json（2026-03-04 ~ 2026-11-30，
本地 JSON；沙箱内 Bitget 直连被拦，未做增量刷新）。

用法：py nvda_opt_closeonly.py [15m|30m|1h ...]   # 缺省三周期全跑
"""
import os, sys, json, datetime as dt
from itertools import product

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "backend"))

import numpy as np
import backtest_engine as bt
from indicators import ta_atr
from position import ExitRules

SYM = "NVDA"
DATA_DIR = os.path.join(ROOT, "backend", "backtest", "data")
FILES = {"15m": "NVDA_2026_15m.json", "30m": "NVDA_2026_30m.json",
         "1h": "NVDA_2026_1H.json"}
FEE = 0.0005          # 每边 0.05%，往返 0.1%
IS_FRAC = 0.70
RATIOS = (30.0, 50.0, 70.0)
SL_GRID = (("st", 2.0), ("st", 3.0), ("pct", 1.0), ("pct", 1.5), ("pct", 2.0), ("pct", 3.0))

TF_CFG = {
    "15m": dict(st=[(p, m) for p in (8, 12, 15, 20, 24) for m in (3.0, 4.0, 5.0, 6.0)],
                gates=[None] + [(w, t) for w in (480, 960, 1920, 3840) for t in (0.85, 0.90, 0.95)],
                tp=(1.0, 1.5, 2.0, 2.5, 3.0)),
    "30m": dict(st=[(p, m) for p in (8, 12, 15, 20, 24) for m in (3.0, 4.0, 5.0, 6.0)],
                gates=[None] + [(w, t) for w in (240, 480, 960, 1920) for t in (0.85, 0.90, 0.95)],
                tp=(1.0, 1.5, 2.0, 2.5, 3.0)),
    "1h": dict(st=[(p, m) for p in (8, 10, 12, 15, 20) for m in (3.0, 4.0, 5.0, 6.0)],
               gates=[None] + [(w, t) for w in (120, 240, 480, 720, 1440, 2160) for t in (0.85, 0.90, 0.95)],
               tp=(1.5, 2.0, 2.5, 3.0)),
}

# 43 线上现行 NVDA 配置（2026-11-30 同步；flip_mode=close_only 已于 12-07 写入）
LIVE_43 = dict(tf="30m", st=(20, 6), gate=(240, 0.85), tp=2.0, ratio=50.0,
               sl_mode="st", sl=2.0, trail=True)


def load(tf):
    raw = json.load(open(os.path.join(DATA_DIR, FILES[tf]), encoding="utf-8"))
    bars = sorted([dict(ts=int(b["ts"]), o=float(b["o"]), h=float(b["h"]),
                        l=float(b["l"]), c=float(b["c"])) for b in raw],
                  key=lambda b: b["ts"])
    # 断崖检查（拆股/重定基）：|相邻收盘涨跌|>50% 则整体缩放断崖前价格
    for i in range(1, len(bars)):
        r = bars[i]["c"] / bars[i - 1]["c"]
        if abs(r - 1) > 0.5:
            f = r
            for b in bars[:i]:
                b["o"] *= f; b["h"] *= f; b["l"] *= f; b["c"] *= f
            print(f"[复权] 检测到价格断崖 "
                  f"{dt.datetime.fromtimestamp(bars[i]['ts']/1000, dt.UTC):%Y-%m-%d} ×{f:.4f}")
            break
    return bars


def atr_series(bars, p):
    return np.array([np.nan if x is None else x for x in
                     ta_atr([b["h"] for b in bars], [b["l"] for b in bars],
                            [b["c"] for b in bars], p)], dtype=float)


_PCT_CACHE = {}


def pctile(bars, p, window):
    """含自身的 rolling 分位（与实盘 atr_percentile_at / btc_opt_closeonly 一致；
    K 线不足 p+window 时 None → 闸门不生效）。"""
    key = (p, window, len(bars))
    if key in _PCT_CACHE:
        return _PCT_CACHE[key]
    atr = atr_series(bars, p)
    n = len(atr)
    out = np.full(n, np.nan)
    for i in range(n):
        if i + 1 < p + window or np.isnan(atr[i]):
            continue
        w = atr[i - window + 1:i + 1]
        w = w[~np.isnan(w)]
        if len(w):
            out[i] = (w <= atr[i]).sum() / len(w)
    _PCT_CACHE[key] = out
    return out


def net_returns(engine):
    tr = sorted(engine["trades_list"], key=lambda t: t["entry_ts"])
    init, cum, out = engine["init_cash"], 0.0, []
    for t in tr:
        eq = init + cum
        out.append((t["entry_ts"], t["pnl"] / eq if eq > 0 else 0.0))
        cum += t["pnl"]
    return out


def score(rs):
    if not rs:
        return dict(n=0, total=0.0, pf=0.0, dd=0.0, win=0.0)
    eq = peak = 1.0; dd = 0.0; gw = gl = 0.0; wins = 0
    for r in rs:
        eq *= 1 + r; peak = max(peak, eq); dd = max(dd, 1 - eq / peak)
        if r > 0: wins += 1; gw += r
        else: gl += -r
    return dict(n=len(rs), total=(eq - 1) * 100, dd=dd * 100,
                pf=gw / gl if gl > 0 else float("inf"), win=wins / len(rs) * 100)


def run(bars, p, m, gate, tp, ratio, sl_mode, sl, trail=True):
    if gate:
        g = pctile(bars, p, gate[0])
        thr = gate[1]
        gmap = {bars[i]["ts"]: (g[i] >= thr) for i in range(len(bars)) if not np.isnan(g[i])}
        block_if = lambda ts: gmap.get(ts, False)  # noqa: E731
    else:
        block_if = None
    rules = ExitRules(enabled=True, tp1_pct=tp, tp1_ratio=ratio,
                      move_sl_to_entry=True, sl_mode=sl_mode, sl_pct=sl,
                      trail_with_st=trail, reverse_close=False)
    return bt.run_backtest(bars, {"periods": p, "multiplier": m}, fee_rate=FEE,
                           exit_rules=rules, flip_mode="close_only",
                           block_if=block_if, full_trades=True)


def robust(engine, is_end_ts):
    rows = net_returns(engine)
    si = score([r for ts, r in rows if ts <= is_end_ts])
    so = score([r for ts, r in rows if ts > is_end_ts])
    s = score([r for _, r in rows])
    ok = (so["pf"] > 1.0 and si["total"] > 0 and so["n"] >= 8
          and s["n"] >= 15 and s["dd"] <= 15.0)
    return ok, s, si, so


def line(ok, s, so):
    return (f"[{'PASS' if ok else '----'}] 全={s['total']:+7.1f}% OOS={so['total']:+7.1f}% "
            f"n={s['n']:3d} PF={s['pf']:.2f} 胜={s['win']:.0f}% dd={s['dd']:.1f}%")


def fmt(ts):
    return dt.datetime.fromtimestamp(ts / 1000, dt.UTC).strftime("%Y-%m-%d")


def opt(tf):
    bars = load(tf)
    n = len(bars)
    if n < 400:
        print(f"\n===== {tf}: 仅 {n} 根，跳过 =====")
        return []
    is_end_ts = bars[int(n * IS_FRAC)]["ts"]
    cfg = TF_CFG[tf]
    print(f"\n===== {SYM} {tf}  close_only  {n} 根  {fmt(bars[0]['ts'])} ~ {fmt(bars[-1]['ts'])} =====")
    print(f"IS/OOS 分界 {fmt(is_end_ts)}  费 {FEE*2*100:.1f}%/笔")

    base = dict(tp=2.0, ratio=70.0, sl_mode="st", sl=2.0)
    print("\n-- 阶段1 ST periods×multiplier（TP1 2%/70% + 保本 + ST跟踪, sl=st2%, 无闸门）--")
    st_res = []
    for p, m in cfg["st"]:
        e = run(bars, p, m, None, **base)
        ok, s, si, so = robust(e, is_end_ts)
        print(f"  {p:>2d}x{m:g}  {line(ok, s, so)}")
        st_res.append(((ok, s["total"], so["total"]), p, m))
    st_res.sort(key=lambda x: x[0], reverse=True)
    print("  阶段1 Top5:", [(f"{p}x{m:g}", f"{k[1]:+.1f}%") for k, p, m in st_res[:5]])

    print("\n-- 阶段2 波动高潮闸门（Top3 ST × 窗口×阈值）--")
    g_res = []
    top_st = []
    for k, p, m in st_res:
        if (p, m) not in top_st:
            top_st.append((p, m))
        if len(top_st) == 3:
            break
    for p, m in top_st:
        for gate in cfg["gates"]:
            e = run(bars, p, m, gate, **base)
            ok, s, si, so = robust(e, is_end_ts)
            gname = "无闸门" if gate is None else f"{gate[0]}x{gate[1]:.2f}"
            print(f"  {p:>2d}x{m:g} gate={gname:<10s} {line(ok, s, so)}")
            g_res.append(((ok, s["total"], so["total"]), p, m, gate))
    g_res.sort(key=lambda x: x[0], reverse=True)
    print("  阶段2 Top5:")
    for k, p, m, gate in g_res[:5]:
        gname = "无闸门" if gate is None else f"{gate[0]}x{gate[1]:.2f}"
        print(f"    {p}x{m:g} gate={gname:<10s} 全={k[1]:+.1f}% OOS={k[2]:+.1f}%")

    k0, p, m, gate = g_res[0]
    gname = "无闸门" if gate is None else f"{gate[0]}x{gate[1]:.2f}"
    print(f"\n-- 阶段3 出场精调（{p}x{m:g}, gate={gname}）--")
    e_res = []
    for tp, ratio, (sl_mode, sl) in product(cfg["tp"], RATIOS, SL_GRID):
        e = run(bars, p, m, gate, tp=tp, ratio=ratio, sl_mode=sl_mode, sl=sl)
        ok, s, si, so = robust(e, is_end_ts)
        e_res.append(((ok, s["total"], so["total"]), tp, ratio, sl_mode, sl, s, so))
    e_res.sort(key=lambda x: x[0], reverse=True)
    print("  阶段3 Top8:")
    for k, tp, ratio, sl_mode, sl, s, so in e_res[:8]:
        print(f"    TP1 {tp:g}%/{ratio:g}%  sl={sl_mode}{sl:g}%  {line(k[0], s, so)}")

    out = []
    for k, tp, ratio, sl_mode, sl, s, so in e_res[:3]:
        out.append(dict(tf=tf, st=(p, m), gate=gate, tp=tp, ratio=ratio,
                        sl_mode=sl_mode, sl=sl, ok=k[0], total=s["total"],
                        oos=so["total"], n=s["n"], pf=s["pf"], dd=s["dd"], win=s["win"]))
    return out


def live_ref():
    """43 线上现行 NVDA 配置同口径复跑（30m ST 20x6 gate 240x0.85 TP1 2%/50% sl=st2）。"""
    c = LIVE_43
    bars = load(c["tf"])
    is_end_ts = bars[int(len(bars) * IS_FRAC)]["ts"]
    e = run(bars, c["st"][0], c["st"][1], c["gate"], c["tp"], c["ratio"],
            c["sl_mode"], c["sl"], c["trail"])
    ok, s, si, so = robust(e, is_end_ts)
    print(f"\n===== 43 线上现行配置复跑（{c['tf']} ST {c['st'][0]}x{c['st'][1]:g} "
          f"gate={c['gate'][0]}x{c['gate'][1]:.2f} TP1 {c['tp']:g}%/{c['ratio']:g}% "
          f"sl={c['sl_mode']}{c['sl']:g}%）=====")
    print(f"  {line(ok, s, so)}  IS={si['total']:+.1f}%")


if __name__ == "__main__":
    tfs = [a for a in sys.argv[1:] if a in FILES] or ["15m", "30m", "1h"]
    live_ref()
    res = []
    for tf in tfs:
        res += opt(tf)
    print("\n========== 汇总（每周期前 3 名）==========")
    for r in res:
        g = "无闸门" if r["gate"] is None else f"{r['gate'][0]}x{r['gate'][1]:.2f}"
        print(f"{r['tf']:>4s} ST {r['st'][0]}x{r['st'][1]:g} gate={g:<10s} "
              f"TP1 {r['tp']:g}%/{r['ratio']:g}% sl={r['sl_mode']}{r['sl']:g}%  "
              f"全={r['total']:+.1f}% OOS={r['oos']:+.1f}% n={r['n']} PF={r['pf']:.2f} "
              f"胜={r['win']:.0f}% dd={r['dd']:.1f}% PASS={r['ok']}")
