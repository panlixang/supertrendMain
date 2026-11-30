# -*- coding: utf-8 -*-
"""st_multi.py — 跨品种验证 BTC 实验结论的普遍性（独立脚本，不改现有代码）。

验证两个假设（来自 st_lab.py BTC 1h 阶段2/4 结论）：
  H1 非对称乘数: 多头保护轨乘数 > 空头（BTC 最优 多8/空6）
  H2 宽初始止损: sl_mode=pct 3% 硬初始止损优于 ST 线初始止损
  （组合 H1+H2 在 BTC 上无协同，仅作记录）

方法（每个品种独立、防跨品种拟合）：
  1) 基线选择: 1h 网格 p∈(8,10,12,15,20) × m∈(3,4,5,6)，出场=线上口径 E0，
     取 笔数>=15 中全样本 PF 最高者为该品种基线（与各 *_pattern_opt.py 寻优口径一致）
  2) 变体（唯一修改变量原则，信号网格参数 p 固定为基线值）:
     V1 多(m+1)/空m   V2 多(m+2)/空m   V3 多m/空(m+1)（反向对照）
     V4 基线+pct3初始止损   V5 基线+pct2   V6 V2+pct3（组合）
  3) 汇总: 每个变体对基线的 ΔPF/Δ收益 中位数、改善品种数、IS/OOS 双向一致性

用法: py st_multi.py
"""
import os, sys, json, datetime as dt

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "backend"))
sys.path.insert(0, os.path.join(HERE, "_sndk_dep"))
sys.path.insert(0, HERE)

import st_lab
from st_lab import modular_st, atr_series, run_exit, exit_line, BASE_EXIT, IS_FRAC

DATA_DIR = os.path.join(HERE, "backend", "backtest", "data")
SYMS = ["NVDA", "AMD", "MU", "TSLA", "INTC", "SNDK", "AVGO", "GOOGL",
        "SKHYNIX", "SPCX", "CL", "ETH"]     # BTC 已单独做过，作对照附在最后
GRID_P = (8, 10, 12, 15, 20)
GRID_M = (3.0, 4.0, 5.0, 6.0)


def load_sym(sym, tf="1h"):
    path = os.path.join(DATA_DIR, f"{sym}_2026_{tf}.json")
    if not os.path.exists(path):
        path = os.path.join(DATA_DIR, f"{sym}_2025_2026_{tf}.json")
    with open(path, encoding="utf-8") as f:
        raw = json.load(f)
    bars = [dict(ts=int(b["ts"]), o=float(b["o"]), h=float(b["h"]),
                 l=float(b["l"]), c=float(b["c"])) for b in raw]
    bars.sort(key=lambda b: b["ts"])
    for i in range(1, len(bars)):
        r = bars[i]["c"] / bars[i - 1]["c"]
        if abs(r - 1) > 0.5:
            fac = r
            for b in bars[:i]:
                b["o"] *= fac; b["h"] *= fac; b["l"] *= fac; b["c"] *= fac
            print(f"  [复权] {dt.datetime.fromtimestamp(bars[i]['ts']/1000, dt.UTC):%Y-%m-%d} ×{fac:.4f}")
            break
    return bars


def run(bars, st_id, p, cfg, is_end):
    tr = run_exit(bars, st_id, cfg, atr=atr_series(bars, p, "rma"))
    s = st_lab.score(tr)
    is_t = [t for t in tr if t["ets"] <= is_end]
    oos_t = [t for t in tr if t["ets"] > is_end]
    return dict(n=s["n"], tot=s["total"], pf=s["pf"], dd=s["dd"],
                is_r=st_lab.score(is_t)["total"], oos=st_lab.score(oos_t)["total"])


def pick_baseline(bars, is_end):
    """网格选基线：n>=15 中全样本 PF 最高（并列取 OOS 高者）。"""
    best = None
    for p in GRID_P:
        for m in GRID_M:
            st = modular_st(bars, p=p, m=m)
            r = run(bars, st, p, BASE_EXIT, is_end)
            if r["n"] < 15:
                continue
            key = (r["pf"], r["oos"])
            if best is None or key > best[0]:
                best = (key, p, m, r)
    return best   # (key, p, m, metrics)


def fmt(r):
    return (f"n{r['n']:3d} 全{r['tot']:+8.1f}% PF{r['pf']:5.2f} dd{r['dd']:4.1f}% "
            f"IS{r['is_r']:+8.1f}% OOS{r['oos']:+8.1f}%")


def main():
    all_rows = []   # (sym, variant, baseline_r, variant_r)
    for sym in SYMS:
        bars = load_sym(sym)
        n = len(bars)
        is_end = bars[int(n * IS_FRAC)]["ts"]
        rng = f"{dt.datetime.fromtimestamp(bars[0]['ts']/1000, dt.UTC):%Y-%m-%d}~" \
              f"{dt.datetime.fromtimestamp(bars[-1]['ts']/1000, dt.UTC):%Y-%m-%d}"
        b = pick_baseline(bars, is_end)
        if b is None:
            print(f"\n[{sym}] {n} 根 {rng} — 数据不足，跳过")
            continue
        _, p0, m0, r0 = b
        print(f"\n[{sym}] {n} 根 {rng}  基线 ST {p0}x{m0:g}  基线: {fmt(r0)}")

        variants = [
            ("V1 多(m+1)/空m", dict(m_long=m0 + 1)),
            ("V2 多(m+2)/空m", dict(m_long=m0 + 2)),
            ("V3 多m/空(m+1)", dict(m_short=m0 + 1)),
            ("V4 pct3止损", None),            # 信号=基线，出场换 pct3
            ("V5 pct2止损", None),
            ("V6 V2+pct3", "combo"),
        ]
        rows = []
        st_base = modular_st(bars, p=p0, m=m0)
        st_v2 = modular_st(bars, p=p0, m=m0, m_long=m0 + 2)
        for name, kw in variants:
            if kw is None:
                r = run(bars, st_base, p0, dict(BASE_EXIT, sl_mode="pct",
                        sl_pct=3.0 if name.endswith("3止损") else 2.0), is_end)
            elif kw == "combo":
                r = run(bars, st_v2, p0, dict(BASE_EXIT, sl_mode="pct", sl_pct=3.0), is_end)
            else:
                r = run(bars, modular_st(bars, p=p0, m=m0, **kw), p0, BASE_EXIT, is_end)
            d_pf = r["pf"] - r0["pf"]
            d_tot = r["tot"] - r0["tot"]
            tag = "+" if d_pf > 0 else "-"
            print(f"    {name:<16s} {fmt(r)}   ΔPF{d_pf:+.2f} Δ全{d_tot:+7.1f}% [{tag}]")
            rows.append((sym, name, r0, r))
        all_rows.extend(rows)

    # ---- 汇总 ----
    print("\n" + "=" * 76)
    print("跨品种汇总（Δ 相对各自基线）")
    print("=" * 76)
    print(f"{'变体':<16s} {'改善品种数':<10s} {'ΔPF中位':>8s} {'Δ全中位':>9s} {'IS/OOS双正':>10s} {'双负':>5s}")
    for name in ("V1 多(m+1)/空m", "V2 多(m+2)/空m", "V3 多m/空(m+1)",
                 "V4 pct3止损", "V5 pct2止损", "V6 V2+pct3"):
        sub = [(b, r) for s, nm, b, r in all_rows if nm == name]
        d_pfs = sorted(r["pf"] - b["pf"] for b, r in sub)
        d_tots = sorted(r["tot"] - b["tot"] for b, r in sub)
        wins = sum(1 for b, r in sub if r["pf"] > b["pf"])
        both_pos = sum(1 for b, r in sub
                       if r["is_r"] > b["is_r"] and r["oos"] > b["oos"])
        both_neg = sum(1 for b, r in sub
                       if r["is_r"] < b["is_r"] and r["oos"] < b["oos"])
        med = lambda v: v[len(v) // 2] if v else 0.0
        print(f"{name:<16s} {wins:>4d}/{len(sub):<5d} {med(d_pfs):>+8.2f} "
              f"{med(d_tots):>+8.1f}% {both_pos:>8d} {both_neg:>6d}")


if __name__ == "__main__":
    main()
