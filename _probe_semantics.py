# -*- coding: utf-8 -*-
"""_probe_semantics.py — 用 OKX 公开K线重算 NVDA 30m 翻转序列，对照 43 事件流定位引擎入场语义。"""
import sys, json, datetime as dt, urllib.request

sys.stdout.reconfigure(encoding="utf-8")
sys.path.insert(0, "backend")
sys.path.insert(0, ".")
from st_lab import modular_st
import pandas as pd

def fetch_okx(instId, bar, after=None, max_bars=300):
    """从 OKX 拉 K 线（倒序分页），返回按时间升序的 bars。"""
    out = []
    url = (f"https://www.okx.com/api/v5/market/candles?instId={instId}&bar={bar}&limit=300")
    if after:
        url += f"&after={after}"
    d = json.load(urllib.request.urlopen(url, timeout=15))
    rows = d.get("data", [])
    return rows

# 拉 NVDA 30m 最近 ~500 根（分页）
rows = []
after = None
for _ in range(3):
    r = fetch_okx("NVDA-USDT-SWAP", "30m", after)
    if not r:
        break
    rows.extend(r)
    after = r[-1][0]
bars = []
for x in rows:
    # OKX candles: [ts,o,h,l,c,vol,volCcy,volCcyQuote,confirm]
    bars.append(dict(ts=int(x[0]), o=float(x[1]), h=float(x[2]), l=float(x[3]),
                     c=float(x[4]), confirm=x[8]))
bars.sort(key=lambda b: b["ts"])
print(f"拉到 {len(bars)} 根 30m，{dt.datetime.fromtimestamp(bars[0]['ts']/1000, dt.UTC):%m-%d %H:%M} ~ "
      f"{dt.datetime.fromtimestamp(bars[-1]['ts']/1000, dt.UTC):%m-%d %H:%M} UTC")

st = modular_st(bars, p=20, m=6.0)
flips = sorted([f for f in st["flips"] if f["i"] is not None], key=lambda f: f["i"])

# 闸门 240x0.85（复刻 pct_rank_cached 口径）
from skhynix_pattern_opt import atr_series, pct_rank_cached
pct = pct_rank_cached(bars, 20, min(240, max(200, len(bars)//3)))

print("\n翻转序列（UTC 时间；引擎事件时间戳为 UTC+8 本地）：")
for f in flips:
    i = f["i"]
    t = dt.datetime.fromtimestamp(bars[i]["ts"]/1000, dt.UTC)
    g = "GATED" if (pct[i] is not None and pct[i] >= 0.85) else "     "
    print(f"  {t:%m-%d %H:%M}  {f['type']:<4s} close={bars[i]['c']:.2f}  {g} rank={pct[i] if pct[i] is None else round(pct[i],3)}")

print("\n对照引擎动作（事件流，UTC 时间 = 本地-8h）：")
print("  11-29 15:08 long  open  @149.03   (30m buy flip)")
print("  11-30 01:34 手动部分平 0.6 @148.98")
print("  11-30 12:30 short open  @147.72   (30m sell flip)")
print("  12-01 03:00 long  open  @154.74   (30m buy flip)")
