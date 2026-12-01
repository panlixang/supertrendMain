# -*- coding: utf-8 -*-
"""st_4h_exit.py — BTC 4h 信号 + TP/SL 出场机器网格（6 年验证，独立只读脚本）。

信号：4h（由 6 年 1h 聚合）ST 翻转，收盘确认入场。
出场：线上单档口径（skhynix_pattern_opt.simulate）：
  TP1 达成平 ratio%，move_sl_to_entry 保本；trail_with_st 跟踪；sl_mode=st(ST线)/pct(固定%)
  反向翻转收盘平剩余。无闸门（纯信号+出场，验证出场机器本身）。
数据：backend/_antichop_data/BTCUSDT_1h_2020-2026.csv.gz 聚合 4h。
IS/OOS：2025-01-22（与 BTC/ETH 6 年研究同分界）。

用法: py st_4h_exit.py
"""
import os, sys, csv, gzip, datetime as dt

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "backend"))
sys.path.insert(0, HERE)

from skhynix_pattern_opt import st_of, run_backtest, score

PATH = os.path.join(HERE, "backend", "_antichop_data", "BTCUSDT_1h_2020-2026.csv.gz")
IS_END = dt.datetime(2025, 1, 22, tzinfo=dt.UTC).timestamp() * 1000


def load_1h():
    bars = []
    with gzip.open(PATH, "rt", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            bars.append(dict(ts=int(row["ts"]), o=float(row["o"]), h=float(row["h"]),
                             l=float(row["l"]), c=float(row["c"])))
    bars.sort(key=lambda b: b["ts"])
    return bars


def agg4h(bars):
    out = []
    for b in bars:
        bt = b["ts"] // (4 * 3600 * 1000) * (4 * 3600 * 1000)
        if out and out[-1]["ts"] == bt:
            out[-1]["h"] = max(out[-1]["h"], b["h"])
            out[-1]["l"] = min(out[-1]["l"], b["l"])
            out[-1]["c"] = b["c"]
        else:
            out.append(dict(ts=bt, o=b["o"], h=b["h"], l=b["l"], c=b["c"]))
    return out


def yearly(trades):
    y = {}
    for t in trades:
        yy = dt.datetime.fromtimestamp(t["ets"] / 1000, dt.UTC).year
        y.setdefault(yy, 1.0)
        y[yy] *= (1 + t["ret"])
    return y


def main():
    bars = agg4h(load_1h())
    print(f"4h 根数 {len(bars)}  {dt.datetime.fromtimestamp(bars[0]['ts']/1000, dt.UTC):%Y-%m-%d}~"
          f"{dt.datetime.fromtimestamp(bars[-1]['ts']/1000, dt.UTC):%Y-%m-%d}  IS/OOS 分界 2025-01-22")

    # 基线：纯翻转（无 TP/SL）—— TP1 不可达 + 止损不可达 + 不跟踪
    results = []
    for p, m in ((11, 6.0), (15, 6.0), (10, 6.0), (12, 6.0)):
        st = st_of(bars, p, m)
        pure_cfg = dict(tp1_pct=1e9, tp1_ratio=0.0, sl_pct=1e9, sl_mode="pct",
                        move_sl_to_entry=False, trail_with_st=False)
        tr = run_backtest(bars, st, p, pure_cfg, None)
        s = score(tr)
        s_is = score([t for t in tr if t["ets"] <= IS_END])
        s_oos = score([t for t in tr if t["ets"] > IS_END])
        results.append((s["total"], p, m, "纯翻转(无TP/SL)", 0, 0, "无", False, tr, s, s_is, s_oos))

        for tp in (2.0, 3.0, 5.0, 8.0):
            for ratio in (30.0, 50.0, 70.0):
                for sl_mode, slp in (("st", 0.0), ("pct", 2.0), ("pct", 3.0), ("pct", 5.0)):
                    for trail in (False, True):
                        cfg = dict(tp1_pct=tp, tp1_ratio=ratio, sl_pct=slp, sl_mode=sl_mode,
                                   move_sl_to_entry=True, trail_with_st=trail)
                        tr2 = run_backtest(bars, st, p, cfg, None)
                        s2 = score(tr2)
                        s2i = score([t for t in tr2 if t["ets"] <= IS_END])
                        s2o = score([t for t in tr2 if t["ets"] > IS_END])
                        sl_txt = "st" if sl_mode == "st" else f"pct{slp:g}"
                        results.append((s2["total"], p, m,
                                        f"TP1 {tp:g}%/{ratio:g}%", slp if sl_mode == "pct" else 0,
                                        0, sl_txt, trail, tr2, s2, s2i, s2o))

    results.sort(key=lambda r: r[0], reverse=True)
    print("\nTop 15（按 6 年全样本收益；FE=费 0.1%/笔已含）：")
    print(f"{'ST':>7s} {'出场':<18s} {'止损':>7s} {'跟踪':>4s} {'全样本':>9s} {'dd':>6s} {'IS':>9s} {'OOS':>9s} {'n':>4s} {'PF':>6s}")
    for tot, p, m, exit_txt, _, _, sl_txt, trail, tr, s, s_is, s_oos in results[:15]:
        print(f"{p}x{m:g}  {exit_txt:<18s} {sl_txt:>7s} {'开' if trail else '关':>4s} "
              f"{tot:>+8.1f}% {s['dd']:>5.1f}% {s_is['total']:>+8.1f}% {s_oos['total']:>+8.1f}% "
              f"{s['n']:>4d} {s['pf']:>6.2f}")

    print("\n纯翻转基线对照：")
    for tot, p, m, exit_txt, _, _, sl_txt, trail, tr, s, s_is, s_oos in results:
        if exit_txt.startswith("纯翻转"):
            print(f"{p}x{m:g}  {exit_txt:<18s} {'—':>7s} {'—':>4s} "
                  f"{tot:>+8.1f}% {s['dd']:>5.1f}% {s_is['total']:>+8.1f}% {s_oos['total']:>+8.1f}% "
                  f"{s['n']:>4d} {s['pf']:>6.2f}")

    # 最优组合分年 + 约束检查
    print("\nTop 3 分年收益：")
    for tot, p, m, exit_txt, _, _, sl_txt, trail, tr, s, s_is, s_oos in results[:3]:
        yy = yearly(tr)
        print(f"  {p}x{m:g} {exit_txt} sl={sl_txt} trail={'开' if trail else '关'} 全{tot:+.1f}% dd{s['dd']:.1f}%: "
              + " ".join(f"{y}:{(v-1)*100:+.1f}%" for y, v in sorted(yy.items())))

    print("\ndd<=25% 且 OOS>0 的组合 Top 10：")
    ok = [r for r in results if not r[3].startswith("纯翻转") and r[8+1]["dd"] <= 25.0 and r[8+2]["total"] > 0
          and r[9]["n"] >= 30]
    for tot, p, m, exit_txt, _, _, sl_txt, trail, tr, s, s_is, s_oos in ok[:10]:
        print(f"{p}x{m:g}  {exit_txt:<18s} {sl_txt:>7s} {'开' if trail else '关':>4s} "
              f"{tot:>+8.1f}% {s['dd']:>5.1f}% {s_is['total']:>+8.1f}% {s_oos['total']:>+8.1f}% "
              f"{s['n']:>4d} {s['pf']:>6.2f}")
    if not ok:
        print("  （无）")


if __name__ == "__main__":
    main()
