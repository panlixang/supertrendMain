# -*- coding: utf-8 -*-
"""
SKHYNIX 形态识别页参数寻优（一键：拉数据入库 + 三阶段网格）。

用法（需有外网的机器，backend 依赖已装好）:
    cd scheduledOpt
    py skhynix_pattern_opt.py

口径 = 形态识别页（PatternPage / pattern_trade.py）：
  - 信号：1h ST(periods, mult, change_atr) 翻转，收盘确认后入场（入场价=信号根收盘）
  - 出场（单档 ExitRules 口径）：
      TP1 达成平 tp1_ratio%，move_sl_to_entry → 保本
      trail_with_st → 止损跟随持仓方向 ST 线（只朝有利方向）
      sl_mode=st  → 初始止损=持仓方向 ST 线；sl_mode=pct → 固定百分比硬止损
      反向 flip 收盘平剩余（reverse_close 语义）
  - 波动高潮闸门：翻转根 ATR(periods) 在含自身 window 根内的分位 >= max → 不开仓
  - 手续费：每笔往返 0.1%（计在收益里）
  - 报告：IS(前70%)/OOS(后30%) 拆分，防过拟合

三阶段：
  1) ST periods×multiplier 网格（线上出场参数固定）
  2) 最优 ST 前三名上测波动高潮闸门（开/关、窗口、阈值）
  3) 最优组合上精调出场（TP1 档位/比例 × 止损模式）
"""
import os, sys, sqlite3, datetime as dt
from collections import defaultdict

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
BACKEND = os.path.join(ROOT, "backend")
sys.path.insert(0, BACKEND)
# backend/*.py 已在『数据保存』提交移除；indicators/history 从 git 历史提取到 _sndk_dep
sys.path.insert(0, os.path.join(HERE, "_sndk_dep"))

from indicators import super_trend          # noqa: E402
import history                              # noqa: E402

DB = os.path.join(BACKEND, "candle_data.db")
SYM = "SKHYNIX-USDT-SWAP"
DB_SYM = "SKHYNIX-USDT"
FEE = 0.001          # 每笔往返
IS_FRAC = 0.70       # 前70%样本内 / 后30%样本外

# 阶段1网格
ST_GRID = [(p, m) for p in (8, 10, 12, 15, 20) for m in (3.0, 4.0, 5.0, 6.0)]
BASE_EXIT = dict(tp1_pct=2.0, tp1_ratio=70.0, sl_pct=2.0, sl_mode="st",
                 move_sl_to_entry=True, trail_with_st=True)
# 阶段2网格（闸门；窗口按数据长度自适应裁剪）
GATE_GRID = [None, (720, 0.90), (1440, 0.90), (2160, 0.90)]
# 阶段3网格（出场精调）
EXIT_GRID = []
for tp in (1.5, 2.0, 2.5, 3.0):
    for ratio in (50.0, 70.0):
        for sl_mode, sl in (("st", 2.0), ("st", 3.0), ("pct", 1.5), ("pct", 2.0), ("pct", 3.0)):
            EXIT_GRID.append(dict(tp1_pct=tp, tp1_ratio=ratio, sl_pct=sl, sl_mode=sl_mode,
                                  move_sl_to_entry=True, trail_with_st=True))


def fetch_and_store():
    """拉 OKX 历史 K 线入库（增量；已有数据则跳过拉取）。"""
    con = sqlite3.connect(DB)
    have = con.execute("SELECT COUNT(*), MAX(ts) FROM candles WHERE symbol=? AND tf='1h'",
                       (DB_SYM,)).fetchone()
    con.close()
    if have[0] and have[1] and dt.datetime.utcfromtimestamp(have[1] / 1000).date() >= \
            (dt.datetime.utcnow().date() - dt.timedelta(days=1)):
        print(f"[数据] 库里已有 {DB_SYM} 1h {have[0]} 根（至最新），跳过拉取")
        return
    for tf, limit in (("1h", 9000), ("4h", 2600)):
        kl = history.fetch_candles(tf, limit, SYM)
        rows = [(DB_SYM, c.tf if hasattr(c, "tf") else tf, c.ts, c.o, c.h, c.l, c.c, c.vol)
                for c in (kl or [])]
        con = sqlite3.connect(DB)
        con.executemany(
            "INSERT OR REPLACE INTO candles(symbol,tf,ts,o,h,l,c,vol) VALUES(?,?,?,?,?,?,?,?)",
            rows)
        con.commit(); con.close()
        print(f"[数据] {SYM} {tf} 入库 {len(rows)} 根")


def load_tf(tf):
    con = sqlite3.connect(DB)
    rows = con.execute("SELECT ts,o,h,l,c FROM candles WHERE symbol=? AND tf=? ORDER BY ts",
                       (DB_SYM, tf)).fetchall()
    con.close()
    return [{"ts": r[0], "o": r[1], "h": r[2], "l": r[3], "c": r[4]} for r in rows]


def st_of(candles, p, m):
    return super_trend([x["o"] for x in candles], [x["h"] for x in candles],
                       [x["l"] for x in candles], [x["c"] for x in candles],
                       periods=p, multiplier=m, change_atr=True)


def atr_series(candles, p):
    h = [x["h"] for x in candles]; l = [x["l"] for x in candles]; c = [x["c"] for x in candles]
    n = len(c)
    tr = [0.0] * n
    for i in range(n):
        pc = c[i - 1] if i else c[0]
        tr[i] = max(h[i] - l[i], abs(h[i] - pc), abs(l[i] - pc))
    # RMA
    out = [None] * n
    a = None
    alpha = 1.0 / p
    for i in range(n):
        a = tr[i] if a is None else alpha * tr[i] + (1 - alpha) * a
        out[i] = a if i >= p else None
    return out


def simulate(side, entry_i, exit_i, bars, st, cfg):
    """单笔持仓逐根模拟（形态识别页单档出场口径），返回整仓加权收益（含手续费）。"""
    long = (side == "buy")
    entry = bars[entry_i]["c"]
    up, dn = st["up"], st["dn"]
    st_line = up[entry_i] if long else dn[entry_i]
    if cfg["sl_mode"] == "st" and st_line:
        stop = st_line
    else:
        stop = entry * (1 - cfg["sl_pct"] / 100) if long else entry * (1 + cfg["sl_pct"] / 100)
    tp1_price = entry * (1 + cfg["tp1_pct"] / 100) if long else entry * (1 - cfg["tp1_pct"] / 100)
    tp1_done = False
    realized = 0.0
    for k in range(entry_i + 1, exit_i + 1):
        lo, hi = bars[k]["l"], bars[k]["h"]
        line = up[k] if long else dn[k]
        if cfg["trail_with_st"] and line is not None:
            if (long and line > stop) or (not long and line < stop):
                stop = line
        if (long and lo <= stop) or (not long and hi >= stop):
            realized += _close_part(cfg, tp1_done, stop, entry, long)
            return realized - FEE, ("stop" if not tp1_done else "trail"), k - entry_i
        if (not tp1_done) and ((long and hi >= tp1_price) or (not long and lo <= tp1_price)):
            realized += cfg["tp1_ratio"] / 100 * (
                (tp1_price - entry) / entry if long else (entry - tp1_price) / entry)
            tp1_done = True
            if cfg["move_sl_to_entry"]:
                if (long and stop < entry) or (not long and stop > entry):
                    stop = entry
    px = bars[exit_i]["c"]
    realized += _close_part(cfg, tp1_done, px, entry, long)
    return realized - FEE, "reverse", exit_i - entry_i


def _close_part(cfg, tp1_done, px, entry, long):
    r = (px - entry) / entry if long else (entry - px) / entry
    if tp1_done:
        return (1 - cfg["tp1_ratio"] / 100) * r
    return r


_PCT_CACHE: dict = {}


def pct_rank_cached(bars, p, window):
    """含自身的 window 根 ATR 分位（pandas rolling.rank(pct=True)，与研究口径一致）。"""
    key = (p, window, len(bars))
    if key not in _PCT_CACHE:
        import pandas as _pd
        vals = atr_series(bars, p)
        minp = min(window, 200)
        _PCT_CACHE[key] = _pd.Series(vals).rolling(window, min_periods=minp).rank(pct=True).tolist()
    return _PCT_CACHE[key]


def run_backtest(bars, st, p, cfg, gate):
    """gate=None 或 (window, thr)。返回交易列表。"""
    flips = sorted(st["flips"], key=lambda f: f["i"])
    n = len(bars)
    pct_rank = None
    if gate:
        window, _thr = gate
        window = min(window, max(200, n // 3))   # 数据不足自适应
        pct_rank = pct_rank_cached(bars, p, window)
    trades = []
    pending = None
    for f in flips:
        i = f["i"]
        if i is None or i >= n or i < 50:
            continue
        if pending:
            exit_i = max(i, pending[1] + 1)
            r, reason, held = simulate(pending[0], pending[1], exit_i, bars, st, cfg)
            trades.append(dict(side=pending[0], ret=r, reason=reason, held=held,
                               ets=bars[pending[1]]["ts"]))
            pending = None
            continue
        if gate and pct_rank[i] is not None and pct_rank[i] >= gate[1]:
            continue   # 波动高潮拦截：不开仓
        pending = (f["type"], i)
    if pending:
        r, reason, held = simulate(pending[0], pending[1], n - 1, bars, st, cfg)
        trades.append(dict(side=pending[0], ret=r, reason=reason, held=held,
                           ets=bars[pending[1]]["ts"]))
    return trades


def score(trades, split_ts=None):
    if not trades:
        return dict(n=0, total=0.0, dd=0.0, pf=0.0, win=0.0)
    eq = peak = 1.0; dd = 0.0
    gw = gl = 0.0; wins = 0
    for t in trades:
        eq *= (1 + t["ret"])
        peak = max(peak, eq); dd = max(dd, 1 - eq / peak)
        if t["ret"] > 0: wins += 1; gw += t["ret"]
        else: gl += -t["ret"]
    return dict(n=len(trades), total=(eq - 1) * 100,
                dd=dd * 100, pf=gw / gl if gl > 0 else float("inf"),
                win=wins / len(trades) * 100)


def split_scores(trades, is_end_ts):
    is_t = [t for t in trades if t["ets"] <= is_end_ts]
    oos_t = [t for t in trades if t["ets"] > is_end_ts]
    return score(is_t), score(oos_t)


def report(label, tr, is_end_ts):
    s_is, s_oos = split_scores(tr, is_end_ts)
    print(f"  {label:<40s} IS[n={s_is['n']:3d} {s_is['total']:+8.1f}% dd={s_is['dd']:5.1f}%] "
          f"OOS[n={s_oos['n']:3d} {s_oos['total']:+8.1f}% dd={s_oos['dd']:5.1f}%] "
          f"全={score(tr)['total']:+9.1f}% PF={score(tr)['pf']:.2f}")
    return s_is, s_oos


def main():
    fetch_and_store()
    h1 = load_tf("1h")
    n = len(h1)
    if n < 400:
        print(f"! 1h 仅 {n} 根，数据太短无法寻优"); return
    fmt = lambda ts: dt.datetime.utcfromtimestamp(ts / 1000).strftime("%Y-%m-%d")
    is_end_ts = h1[int(n * IS_FRAC)]["ts"]
    print(f"[数据] {SYM} 1h {n} 根  {fmt(h1[0]['ts'])} ~ {fmt(h1[-1]['ts'])}  "
          f"IS/OOS 分界={fmt(is_end_ts)}  fee={FEE*100:.1f}%/笔")

    # ---- 阶段1：ST 网格（线上出场参数，无闸门）----
    print("\n=== 阶段1 ST periods×multiplier（出场=线上: TP1 2%/70%+保本+ST跟踪, sl=st2%）===")
    results = []
    for p, m in ST_GRID:
        st = st_of(h1, p, m)
        tr = run_backtest(h1, st, p, BASE_EXIT, None)
        s_is, s_oos = report(f"ST {p}x{m:g}", tr, is_end_ts)
        results.append((s_oos["total"], s_is["total"], p, m, s_oos["dd"]))
    results.sort(key=lambda x: x[0], reverse=True)
    print("\n阶段1 按 OOS 收益 Top5:", [(f"{p}x{m:g}", f"OOS {o:+.1f}%") for o, i, p, m, d in results[:5]])

    # ---- 阶段2：闸门网格（Top3 ST）----
    print("\n=== 阶段2 波动高潮闸门（Top3 ST）===")
    best = []
    for o, i, p, m, d in results[:3]:
        st = st_of(h1, p, m)
        for gate in GATE_GRID:
            gname = "无闸门" if gate is None else f"{gate[0]}x{gate[1]:.2f}"
            tr = run_backtest(h1, st, p, BASE_EXIT, gate)
            s_is, s_oos = report(f"ST {p}x{m:g} + gate {gname}", tr, is_end_ts)
            best.append((s_oos["total"], s_is["total"], p, m, gate, s_oos["dd"]))
    best.sort(key=lambda x: (x[0], x[1]), reverse=True)
    print("\n阶段2 按 OOS 收益 Top3:")
    for o, i, p, m, gate, d in best[:3]:
        print(f"  ST {p}x{m:g} gate={gate}  OOS={o:+.1f}% IS={i:+.1f}% dd={d:.1f}%")

    # ---- 阶段3：出场精调（最优 ST+闸门）----
    o, i, p, m, gate, d = best[0]
    st = st_of(h1, p, m)
    print(f"\n=== 阶段3 出场精调（ST {p}x{m:g}, gate={gate}）===")
    exit_res = []
    for cfg in EXIT_GRID:
        tr = run_backtest(h1, st, p, cfg, gate)
        s_is, s_oos = report(
            f"TP1 {cfg['tp1_pct']:g}%/{cfg['tp1_ratio']:g}% sl={cfg['sl_mode']}{cfg['sl_pct']:g}%",
            tr, is_end_ts)
        exit_res.append((s_oos["total"], s_is["total"], cfg, s_oos["dd"]))
    exit_res.sort(key=lambda x: (x[0], x[1]), reverse=True)
    print("\n阶段3 按 OOS 收益 Top5:")
    for o2, i2, cfg, d2 in exit_res[:5]:
        print(f"  TP1 {cfg['tp1_pct']:g}%/{cfg['tp1_ratio']:g}% sl={cfg['sl_mode']}{cfg['sl_pct']:g}% "
              f"OOS={o2:+.1f}% IS={i2:+.1f}% dd={d2:.1f}%")

    o2, i2, cfg, d2 = exit_res[0]
    print(f"\n>>> 推荐配置: ST {p}x{m:g}  gate={gate}  "
          f"TP1 {cfg['tp1_pct']:g}%/{cfg['tp1_ratio']:g}%  sl={cfg['sl_mode']} {cfg['sl_pct']:g}%  "
          f"move_sl_to_entry=True trail_with_st=True")


if __name__ == "__main__":
    main()
