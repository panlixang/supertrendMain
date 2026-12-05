# -*- coding: utf-8 -*-
"""QQQ（纳指100 ETF）历史数据拉取：Yahoo Finance v8 chart API，免 key。

输出格式与 OKX 数据文件一致（{ts(ms),o,h,l,c,vol}，ts 为 UTC 毫秒），可直接喂 ai_learn.py：
  QQQ_2020_2026_1D.json   日线，约 6 年（Yahoo 无限制）
  QQQ_2024_2026_1H.json   小时线，Yahoo 上限 730 天

用法:
  python fetch_qqq_yahoo.py               # 日线 + 小时线都拉
  python fetch_qqq_yahoo.py --bars 1D
  代理同 auto_reopt.py：环境变量 YAHOO_PROXY（默认 http://127.0.0.1:10808，设空串直连）
"""
import os
import sys
import json
import time
import argparse
import datetime as dt
import urllib.request

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

HERE = os.path.dirname(os.path.abspath(__file__))
PROXY = os.environ.get("YAHOO_PROXY", os.environ.get("OKX_PROXY", "http://127.0.0.1:10808"))
SYMBOL = "QQQ"

# (bar 名, yahoo interval, range, 输出文件)
JOBS = [
    ("1D", "1d", "6y", "QQQ_2020_2026_1D.json"),
    ("1H", "1h", "730d", "QQQ_2024_2026_1H.json"),
]


def opener():
    if PROXY:
        return urllib.request.build_opener(urllib.request.ProxyHandler(
            {"http": PROXY, "https": PROXY}))
    return urllib.request.build_opener(urllib.request.ProxyHandler({}))


def yahoo_chart(op, interval: str, rng: str, retries=5):
    url = (f"https://query1.finance.yahoo.com/v8/finance/chart/{SYMBOL}"
           f"?interval={interval}&range={rng}&includePrePost=false&events=div%2Csplit")
    err = None
    for i in range(retries):
        try:
            req = urllib.request.Request(url, headers={
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
                "Accept": "application/json",
            })
            with op.open(req, timeout=30) as r:
                return json.loads(r.read().decode())
        except Exception as e:      # noqa: BLE001
            err = e
            time.sleep(1.5 * (i + 1))
    raise RuntimeError(f"Yahoo 请求失败（重试 {retries} 次）: {err}")


def to_candles(j: dict):
    r = j["chart"]["result"][0]
    ts = r["timestamp"]
    q = r["indicators"]["quote"][0]
    out = []
    for i, t in enumerate(ts):
        o, h, l, c, v = (q["open"][i], q["high"][i], q["low"][i], q["close"][i], q["volume"][i])
        if None in (o, h, l, c):
            continue
        out.append({"ts": int(t) * 1000, "o": float(o), "h": float(h),
                    "l": float(l), "c": float(c), "vol": float(v or 0)})
    out.sort(key=lambda x: x["ts"])
    # ts 去重
    dedup = {x["ts"]: x for x in out}
    return list(dedup.values())


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--bars", default="1D,1H", help="逗号分隔: 1D,1H")
    args = ap.parse_args()
    op = opener()
    want = {b.strip() for b in args.bars.split(",")}
    for bar, interval, rng, fname in JOBS:
        if bar not in want:
            continue
        j = yahoo_chart(op, interval, rng)
        err = j.get("chart", {}).get("error")
        if err:
            print(f"[{bar}] Yahoo 返回错误: {err}")
            continue
        cs = to_candles(j)
        if not cs:
            print(f"[{bar}] 无数据")
            continue
        s = dt.datetime.fromtimestamp(cs[0]["ts"] / 1000, dt.UTC)
        e = dt.datetime.fromtimestamp(cs[-1]["ts"] / 1000, dt.UTC)
        path = os.path.join(HERE, fname)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(cs, f, ensure_ascii=False, separators=(",", ":"))
        print(f"[{bar}] {len(cs)} 根 ({s:%Y-%m-%d} ~ {e:%Y-%m-%d}) → {fname} "
              f"({os.path.getsize(path) // 1024} KB)")


if __name__ == "__main__":
    main()
