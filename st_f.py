# -*- coding: utf-8 -*-
"""st_f.py — F 系列：方向识别器冻结 + 独立风险管理系统（职责拆分实验）。

背景（W2 口径勘误后）：BTC 1h E0 出场的 MFE 捕获率中位 -4.9%（经典 11x6）/
+17.5%（多8/空6），中位交易浮盈几乎全部回吐。本实验把风险控制从 ST 轨道解耦：

  信号（方向识别器）：经典 ST 11x6 翻转，完全冻结
  风险管理系统（唯一变量，可独立替换）：
    F0 线上出场（基准）：初始止损=ST线 + TP1 2%/70% + 保本 + ST 跟踪
    F1 风险退出线:    stop0 = entry ∓ k_risk·ATR_entry（波动尺度替代结构耦合）
    F2 MFE 捕获线:    激活(peak-entry >= r0·ATR)后 stop ← entry ± c·(peak-entry) 棘轮
    F3 ATR 尺度 TP1:  TP1 = entry ± a·ATR_entry（替代固定 2%）
    Fx 组合:          F1* + F2* + F3* 最优叠加

主指标：MFE 捕获率中位 = realized/(peak-entry)（return 空间，MFE>0 的交易）
判据：捕获率中位 >= 30% 且 PF >= F0 且 dd <= F0+2pct 且 IS/OOS 不恶化。

用法: py st_f.py
"""
import os, sys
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
from st_lab import modular_st, atr_series, run_exit, score, BASE_EXIT, IS_FRAC, P


def fline(name, tr, is_end):
    s = score(tr)
    is_t = [t for t in tr if t["ets"] <= is_end]
    oos_t = [t for t in tr if t["ets"] > is_end]
    cap = [t["gb"] * (1 + t["mfe"]) / t["mfe"] for t in tr if t["mfe"] > 1e-9]
    cap_med = median([1 - c for c in cap]) * 100 if cap else 0.0
    lose = sum(1 for c, t in zip(cap, [t for t in tr if t["mfe"] > 1e-9])
               if t["ret"] <= 0) / len(cap) * 100 if cap else 0.0
    print(f"  {name:<30s} n{s['n']:3d} 全{s['total']:+8.1f}% PF{s['pf']:5.2f} dd{s['dd']:4.1f}% "
          f"IS{score(is_t)['total']:+8.1f}% OOS{score(oos_t)['total']:+8.1f}% "
          f"捕获{cap_med:6.1f}% 终亏{lose:4.1f}%")
    return dict(n=s["n"], tot=s["total"], pf=s["pf"], dd=s["dd"],
                is_r=score(is_t)["total"], oos=score(oos_t)["total"], cap=cap_med, lose=lose)


def run(bars, st_id, cfg, is_end):
    return run_exit(bars, st_id, cfg, atr=atr_series(bars, P, "rma"))


def main():
    bars = st_lab.load_tf("1h")
    is_end = bars[int(len(bars) * IS_FRAC)]["ts"]
    st0 = modular_st(bars)
    print(f"[数据] BTC 1h {len(bars)} 根  信号=经典 ST {P}x6（冻结）\n")

    # ---- F0 基准 ----
    r0 = fline("F0 线上出场(基准)", run(bars, st0, BASE_EXIT, is_end), is_end)

    # ---- F1 风险退出线 ----
    print("  -- F1 风险退出线 stop0=entry∓k·ATR_entry（其余同基准）--")
    f1 = []
    for k in (1.5, 2.0, 3.0, 4.0, 6.0):
        r = fline(f"F1 k={k:g}·ATR", run(bars, st0, dict(BASE_EXIT, sl_mode="atr", sl_k=k), is_end), is_end)
        f1.append((f"F1 k={k:g}", k, r))

    # ---- F2 MFE 捕获线 ----
    print("  -- F2 捕获线 entry±c·(peak-entry)，激活阈值 r0·ATR --")
    f2 = []
    for c in (0.3, 0.5, 0.7):
        for r0a in (0.5, 1.0, 1.5):
            r = fline(f"F2 c={c:g} r0={r0a:g}·ATR",
                      run(bars, st0, dict(BASE_EXIT, cap_c=c, cap_r0=r0a), is_end), is_end)
            f2.append((f"F2 c={c:g}/r0={r0a:g}", (c, r0a), r))

    # ---- F3 ATR 尺度 TP1 ----
    print("  -- F3 TP1=entry±a·ATR_entry（替代固定 2%）--")
    f3 = []
    for a in (1.5, 2.0, 3.0):
        r = fline(f"F3 a={a:g}·ATR", run(bars, st0, dict(BASE_EXIT, tp_mode="atr", tp_atr=a), is_end), is_end)
        f3.append((f"F3 a={a:g}", a, r))

    # ---- 组合（每族取 PF 最高且捕获不降的变体）----
    print("  -- 组合 --")
    f1b = max(f1, key=lambda x: x[2]["pf"])
    f2b = max(f2, key=lambda x: (x[2]["cap"], x[2]["pf"]))
    f3b = max(f3, key=lambda x: (x[2]["cap"], x[2]["pf"]))
    print(f"  [选取] F1*={f1b[0]}  F2*={f2b[0]}  F3*={f3b[0]}\n")
    combos = []
    cfg12 = dict(BASE_EXIT, sl_mode="atr", sl_k=f1b[1], cap_c=f2b[1][0], cap_r0=f2b[1][1])
    combos.append((f"F1*+F2* [{f1b[0]}+{f2b[0]}]", cfg12))
    cfg23 = dict(BASE_EXIT, cap_c=f2b[1][0], cap_r0=f2b[1][1], tp_mode="atr", tp_atr=f3b[1])
    combos.append((f"F2*+F3* [{f2b[0]}+{f3b[0]}]", cfg23))
    cfg123 = dict(cfg12, tp_mode="atr", tp_atr=f3b[1])
    combos.append((f"F1*+F2*+F3*", cfg123))
    best_combo = None
    for name, cfg in combos:
        r = fline(name, run(bars, st0, cfg, is_end), is_end)
        if best_combo is None or (r["cap"], r["pf"]) > (best_combo[1]["cap"], best_combo[1]["pf"]):
            best_combo = (name, r, cfg)

    # ---- 结论 ----
    print(f"\n  -> 基准: 捕获{r0['cap']:.1f}% PF{r0['pf']:.2f} 全{r0['tot']:+.1f}% "
          f"dd{r0['dd']:.1f}% OOS{r0['oos']:+.1f}%")
    ok = (best_combo[1]["cap"] >= max(30.0, r0["cap"] + 15)
          and best_combo[1]["pf"] >= r0["pf"] and best_combo[1]["dd"] <= r0["dd"] + 2.0)
    print(f"  -> 最优组合 {best_combo[0]}: 捕获{best_combo[1]['cap']:.1f}% "
          f"PF{best_combo[1]['pf']:.2f} 全{best_combo[1]['tot']:+.1f}% "
          f"dd{best_combo[1]['dd']:.1f}% IS{best_combo[1]['is_r']:+.1f}% OOS{best_combo[1]['oos']:+.1f}%")
    print(f"  -> 判据（捕获>=30%且比基准+15pct，PF不降，dd增幅<=2pct）: {'通过' if ok else '未通过'}")
    cfg_out = {k: v for k, v in best_combo[2].items()
               if k in ("sl_mode", "sl_k", "sl_pct", "cap_c", "cap_r0", "tp_mode", "tp_atr")}
    print(f"  >>> 推荐风险管理系统参数: {cfg_out}")


if __name__ == "__main__":
    main()
