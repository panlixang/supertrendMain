# -*- coding: utf-8 -*-
"""INTC 形态识别页参数寻优（15m / 30m / 1h 三周期，三阶段网格）。

口径与 sndk_pattern_opt.py / skhynix_pattern_opt.py 完全一致：
  - 信号：各周期 ST(periods, mult) 翻转，收盘确认后入场（入场价=信号根收盘）
  - 出场（单档 ExitRules 口径）：
      TP1 达成平 tp1_ratio%，move_sl_to_entry → 保本
      trail_with_st → 止损跟随持仓方向 ST 线（只朝有利方向）
      sl_mode=st  → 初始止损=持仓方向 ST 线；sl_mode=pct → 固定百分比硬止损
      反向 flip 收盘平剩余
  - 波动高潮闸门：翻转根 ATR(periods) 在含自身 window 根内的分位 >= max → 不开仓
  - 手续费：每笔往返 0.1%
  - IS(前70%) / OOS(后30%) 拆分

稳健选优目标（与 SNDK 一致，不追 OOS 极值）：
  硬约束 pass: PF_oos>1 & IS>0 & OOS笔数>=8 & 全样本笔数>=15 & 最大回撤<=15%
  软目标 rank: 达标集合内 最大化 全样本收益（OOS 作 tiebreak）

数据：INTC 永续在 Bitget（INTCUSDT，OKX 无此合约），直连分页拉取；
沙箱内需走代理：INTC_PROXY=http://127.0.0.1:10808（不设则用系统默认）。
"""
import os, sys, json, datetime as dt

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

HERE = os.path.dirname(os.path.abspath(__file__))
BACKEND = os.path.join(HERE, "backend")
sys.path.insert(0, BACKEND)

from skhynix_pattern_opt import st_of, run_backtest, score  # noqa: E402

DB = os.path.join(BACKEND, "candle_data.db")
BITGET_SYM = "INTCUSDT"
DB_SYM = "INTC-USDT"
FEE = 0.001          # 每笔往返
IS_FRAC = 0.70       # 前70%样本内 / 后30%样本外

PROXY = os.environ.get("INTC_PROXY", "http://127.0.0.1:10808")

# ── 每周期网格（与 SNDK 完全一致）──────────────────────────
TF_CFG = {
    "15m": dict(
        fetch=6000,
        st=[(p, m) for p in (8, 12, 15, 20, 24) for m in (3.0, 4.0, 5.0, 6.0)],
        gates=[None] + [(w, t) for w in (480, 960, 1920, 3840) for t in (0.85, 0.90, 0.95)],
        tp=(1.0, 1.5, 2.0, 2.5, 3.0),
    ),
    "30m": dict(
        fetch=5000,
        st=[(p, m) for p in (8, 12, 15, 20, 24) for m in (3.0, 4.0, 5.0, 6.0)],
        gates=[None] + [(w, t) for w in (240, 480, 960, 1920) for t in (0.85, 0.90, 0.95)],
        tp=(1.0, 1.5, 2.0, 2.5, 3.0),
    ),
    "1h": dict(
        fetch=4000,
        st=[(p, m) for p in (8, 10, 12, 15, 20) for m in (3.0, 4.0, 5.0, 6.0)],
        gates=[None] + [(w, t) for w in (120, 240, 480, 720, 1440) for t in (0.85, 0.90, 0.95)],
        tp=(1.5, 2.0, 2.5, 3.0),
    ),
}
RATIOS = (50.0, 70.0)
SL_GRID = (("st", 2.0), ("st", 3.0), ("pct", 1.0), ("pct", 1.5), ("pct", 2.0), ("pct", 3.0))


def base_exit(tp, ratio, sl_mode, sl):
    return dict(tp1_pct=tp, tp1_ratio=ratio, sl_pct=sl, sl_mode=sl_mode,
                move_sl_to_entry=True, trail_with_st=True)


# ── 数据获取（Bitget 直连分页）──────────────────────────────
def _opener():
    import urllib.request as _u
    if PROXY:
        return _u.build_opener(_u.ProxyHandler({"http": PROXY, "https": PROXY}))
    return _u.build_opener(_u.ProxyHandler({}))


def _bg_get(opener, url, retries=5):
    import urllib.request as _u
    import time as _t
    last = None
    for i in range(retries):
        try:
            return json.loads(opener.open(url, timeout=20).read())
        except Exception as e:
            last = e
            _t.sleep(1.0 * (i + 1))
    print(f"[数据] 请求失败(重试{retries}次后放弃该页): {last}")
    return None


BITGET_GRAN = {"15m": "15m", "30m": "30m", "1h": "1H"}


def fetch_tf(tf, limit):
    import time as _t
    gran = BITGET_GRAN[tf]
    opener = _opener()
    out = {}
    end = int(_t.time() * 1000)
    miss = 0
    while len(out) < limit:
        url = (f"https://api.bitget.com/api/v2/mix/market/candles"
               f"?productType=usdt-futures&symbol={BITGET_SYM}"
               f"&granularity={gran}&limit=200&endTime={end}")
        d = _bg_get(opener, url)
        if not d or d.get("code") != "00000" or not d.get("data"):
            miss += 1
            if miss >= 3:
                print(f"[数据] Bitget {tf} 连续 3 页失败，保留已拉取 {len(out)} 根")
                break
            _t.sleep(2)
            continue
        miss = 0
        rows = d["data"]
        for r in rows:
            out[int(r[0])] = dict(ts=int(r[0]), o=float(r[1]), h=float(r[2]),
                                  l=float(r[3]), c=float(r[4]))
        old = min(int(r[0]) for r in rows)
        if old >= end:
            break
        end = old - 1
        if len(rows) < 200:
            break
        _t.sleep(0.05)
    bars = [out[k] for k in sorted(out)]
    print(f"[数据] Bitget {BITGET_SYM} {tf} 拉取 {len(bars)} 根")
    return bars


def adjust_break(bars):
    """自动复权：检测相邻收盘 |涨跌|>50% 的断崖（拆股/重定基），
    把断崖之前的价格整体缩放，保证收益类指标连续。"""
    for i in range(1, len(bars)):
        r = bars[i]["c"] / bars[i - 1]["c"]
        if abs(r - 1) > 0.5:
            f = r
            for b in bars[:i]:
                b["o"] *= f; b["h"] *= f; b["l"] *= f; b["c"] *= f
            print(f"[复权] 检测到价格断崖 "
                  f"{dt.datetime.fromtimestamp(bars[i]['ts']/1000, dt.UTC):%Y-%m-%d} "
                  f"×{f:.4f}（已把之前数据整体缩放）")
            break
    return bars


def store_tf(tf, bars):
    import sqlite3
    con = sqlite3.connect(DB)
    con.executemany(
        "INSERT OR REPLACE INTO candles(symbol,tf,ts,o,h,l,c,vol) VALUES(?,?,?,?,?,?,?,?)",
        [(DB_SYM, tf, b["ts"], b["o"], b["h"], b["l"], b["c"], 0.0) for b in bars])
    con.commit(); con.close()


def load_db_tf(tf):
    import sqlite3
    con = sqlite3.connect(DB)
    rows = con.execute("SELECT ts,o,h,l,c FROM candles WHERE symbol=? AND tf=? ORDER BY ts",
                       (DB_SYM, tf)).fetchall()
    con.close()
    return [{"ts": r[0], "o": r[1], "h": r[2], "l": r[3], "c": r[4]} for r in rows]


def load_tf(tf):
    bars = load_db_tf(tf)
    if len(bars) < 300:
        fresh = fetch_tf(tf, TF_CFG[tf]["fetch"])
        if fresh:
            store_tf(tf, fresh)
            bars = load_db_tf(tf)
    return adjust_break(bars)


# ── 稳健评估（与 SNDK 一致）────────────────────────────────
def robust(tr, is_end_ts):
    if not tr:
        return False, 0.0, 0.0, 0, 0.0, 0, 999.0
    sub_is = [t for t in tr if t["ets"] <= is_end_ts]
    sub_oos = [t for t in tr if t["ets"] > is_end_ts]
    si, so = score(sub_is), score(sub_oos)
    s = score(tr)
    wins = sum(1 for t in tr if t["ret"] > 0)
    eq = peak = 1.0; dd = 0.0
    for t in tr:
        eq *= (1 + t["ret"]); peak = max(peak, eq); dd = max(dd, 1 - eq / peak)
    ok = (so["pf"] > 1.0 and si["total"] > 0 and so["n"] >= 8
          and s["n"] >= 15 and dd <= 0.15)
    return ok, s["total"], so["total"], s["n"], s["pf"], wins, dd * 100


def line(ok, total, oos, n, pf, wins, dd):
    tag = "PASS" if ok else "----"
    return (f"[{tag}] 全={total:+8.1f}% OOS={oos:+8.1f}% n={n:3d} "
            f"PF={pf:.2f} 胜{wins} dd={dd:.1f}%")


def rank_key(m):
    return (m[0], m[1], m[2])   # ok, 全样本, OOS


# ── 单周期三阶段寻优（与 SNDK 一致）────────────────────────
def opt_tf(tf):
    bars = load_tf(tf)
    n = len(bars)
    fmt = lambda ts: dt.datetime.fromtimestamp(ts / 1000, dt.UTC).strftime("%Y-%m-%d")
    if n < 400:
        print(f"\n===== {tf}: 仅 {n} 根，数据太短，跳过 =====")
        return None
    is_end_ts = bars[int(n * IS_FRAC)]["ts"]
    cfg = TF_CFG[tf]
    gate_cap = min(3840, max(200, n // 3))
    gates = []
    _seen_g = set()
    for gate in cfg["gates"]:
        if gate is None:
            gates.append(None)
            continue
        wcapped = min(gate[0], gate_cap)
        if (wcapped, gate[1]) in _seen_g:
            continue
        _seen_g.add((wcapped, gate[1]))
        gates.append(gate)
    print(f"\n===== INTC {tf}  {n} 根  {fmt(bars[0]['ts'])} ~ {fmt(bars[-1]['ts'])} =====")
    print(f"IS/OOS 分界={fmt(is_end_ts)}  fee={FEE*100:.1f}%/笔  闸门窗口上限={gate_cap}")

    # 阶段1：ST 网格（线上出场参数，无闸门）
    base = base_exit(2.0, 70.0, "st", 2.0)
    print(f"\n-- 阶段1 ST periods×multiplier（出场: TP1 2%/70%+保本+ST跟踪, sl=st2%）--")
    st_res = []
    for p, m in cfg["st"]:
        st = st_of(bars, p, m)
        tr = run_backtest(bars, st, p, base, None)
        mm = robust(tr, is_end_ts)
        print(f"  ST {p:>2d}x{m:g}  {line(*mm)}")
        st_res.append((rank_key(mm), p, m))
    st_res.sort(key=lambda x: x[0], reverse=True)
    print("  阶段1 Top5:",
          [(f"{p}x{m:g}", f"{k[1]:+.1f}%") for k, p, m in st_res[:5]])

    # 阶段2：闸门网格（Top3 ST）
    print(f"\n-- 阶段2 波动高潮闸门（Top3 ST × 窗口×阈值）--")
    g_res = []
    seen_st = set()
    top_st = []
    for k, p, m in st_res:
        if (p, m) not in seen_st:
            seen_st.add((p, m)); top_st.append((p, m))
        if len(top_st) == 3:
            break
    for p, m in top_st:
        st = st_of(bars, p, m)
        for gate in gates:
            tr = run_backtest(bars, st, p, base, gate)
            mm = robust(tr, is_end_ts)
            gname = "无闸门" if gate is None else f"{gate[0]}x{gate[1]:.2f}"
            print(f"  ST {p:>2d}x{m:g} gate={gname:<10s} {line(*mm)}")
            g_res.append((rank_key(mm), p, m, gate))
    g_res.sort(key=lambda x: x[0], reverse=True)
    print("  阶段2 Top5:")
    for k, p, m, gate in g_res[:5]:
        gname = "无闸门" if gate is None else f"{gate[0]}x{gate[1]:.2f}"
        print(f"    ST {p}x{m:g} gate={gname:<10s} 全={k[1]:+.1f}% OOS={k[2]:+.1f}%")

    # 阶段3：出场精调（最优 ST+闸门）
    k0, p, m, gate = g_res[0]
    st = st_of(bars, p, m)
    gname = "无闸门" if gate is None else f"{gate[0]}x{gate[1]:.2f}"
    print(f"\n-- 阶段3 出场精调（ST {p}x{m:g}, gate={gname}）--")
    e_res = []
    for tp in cfg["tp"]:
        for ratio in RATIOS:
            for sl_mode, sl in SL_GRID:
                cfgx = base_exit(tp, ratio, sl_mode, sl)
                tr = run_backtest(bars, st, p, cfgx, gate)
                mm = robust(tr, is_end_ts)
                e_res.append((rank_key(mm), cfgx, mm))
    e_res.sort(key=lambda x: x[0], reverse=True)
    print("  阶段3 Top5:")
    for k, cfgx, mm in e_res[:5]:
        print(f"    TP1 {cfgx['tp1_pct']:g}%/{cfgx['tp1_ratio']:g}% "
              f"sl={cfgx['sl_mode']}{cfgx['sl_pct']:g}%  {line(*mm)}")

    k_best, cfg_best, m_best = e_res[0]
    print(f"\n>>> INTC {tf} 推荐: ST {p}x{m:g}  gate={gname}  "
          f"TP1 {cfg_best['tp1_pct']:g}%/{cfg_best['tp1_ratio']:g}%  "
          f"sl={cfg_best['sl_mode']} {cfg_best['sl_pct']:g}%  "
          f"move_sl_to_entry=True trail_with_st=True")
    return dict(tf=tf, st=(p, m), gate=gate, exit=cfg_best, metrics=k_best, n=n)


def main():
    print("=== 拉取 INTC 15m/30m/1h 数据入库（Bitget 直连，走代理）===")
    for tf in TF_CFG:
        fresh = fetch_tf(tf, TF_CFG[tf]["fetch"])
        if fresh:
            store_tf(tf, fresh)
    out = []
    for tf in ("15m", "30m", "1h"):
        try:
            r = opt_tf(tf)
            if r:
                out.append(r)
        except Exception as e:
            import traceback; traceback.print_exc()
            print(f"! {tf} 寻优失败: {e}")

    print("\n========== 汇总推荐 ==========")
    for r in out:
        gname = "无闸门" if r["gate"] is None else f"{r['gate'][0]}x{r['gate'][1]:.2f}"
        c = r["exit"]
        mk = r["metrics"]
        print(f"{r['tf']:>4s}: ST {r['st'][0]}x{r['st'][1]:g}  闸门 {gname}  "
              f"TP1 {c['tp1_pct']:g}%/{c['tp1_ratio']:g}%  sl={c['sl_mode']}{c['sl_pct']:g}%  "
              f"全样本={mk[1]:+.1f}% OOS={mk[2]:+.1f}% PASS={mk[0]}")


if __name__ == "__main__":
    main()
