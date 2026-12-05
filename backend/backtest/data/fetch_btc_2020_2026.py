# -*- coding: utf-8 -*-
"""BTC 6 年历史数据补拉：2020-01-01 ~ 2024-12-30（与现有 2025_2026 文件拼接）。

数据源: OKX /api/v5/market/history-candles（每页最多 100 根，after 游标向更早翻页）。
输出:  backend/backtest/data/BTC_2020_2026_{15m,30m,1H}.json
      = 新拉的历史 + 已有 BTC_2025_2026_*.json 合并去重，按 ts 升序。

用法（需要能访问 OKX，走代理同 auto_reopt.py）:
  python fetch_btc_2020_2026.py                 # 拉全部三个周期
  python fetch_btc_2020_2026.py --bars 1H       # 只拉 1H
  环境变量 OKX_PROXY 默认 http://127.0.0.1:10808，设为空串则直连。

注意: OKX history-candles 对永续合约的可用深度一般到 2019~2021 年不等，
      若拉到接口最早记录会提前停止并在日志中注明实际起点。
"""
import os
import sys
import json
import time
import argparse
import urllib.request

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

HERE = os.path.dirname(os.path.abspath(__file__))
OKX_HOSTS = ["www.okx.com", "aws.okx.com"]
PROXY = os.environ.get("OKX_PROXY", "http://127.0.0.1:10808")
INST_ID = "BTC-USDT-SWAP"

# 目标起点（含）。OKX 的 after 游标：返回 ts < after 的记录
START_TS = int(__import__("datetime").datetime(2020, 1, 1, tzinfo=__import__("datetime").timezone.utc).timestamp() * 1000)

BARS = {"15m": "15m", "30m": "30m", "1H": "1H"}
PAGE = 100                 # history-candles 上限 100
SLEEP = 0.25               # 限频 20 req/2s，留足余量
EXISTING = {"15m": "BTC_2025_2026_15m.json",
            "30m": "BTC_2025_2026_30m.json",
            "1H": "BTC_2025_2026_1H.json"}


def opener():
    if PROXY:
        return urllib.request.build_opener(urllib.request.ProxyHandler(
            {"http": PROXY, "https": PROXY}))
    return urllib.request.build_opener(urllib.request.ProxyHandler({}))


def okx_get(op, url, retries=6):
    err = None
    for i in range(retries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            return json.loads(op.open(req, timeout=25).read())
        except Exception as e:      # noqa: BLE001
            err = e
            time.sleep(1.0 * (i + 1))
    print(f"    ! 请求失败（已重试 {retries} 次）: {err}")
    return None


def fetch_bar(op, bar: str):
    """从既有数据最早一根开始向 2020-01-01 方向翻页，返回旧历史列表。"""
    existing_path = os.path.join(HERE, EXISTING[bar])
    existing = json.load(open(existing_path, encoding="utf-8"))
    first_ts = existing[0]["ts"]
    print(f"[{bar}] 已有 {len(existing)} 根（起点 {first_ts}），向更早翻页…")

    collected = {}
    after = first_ts
    pages = fails = 0
    while after and after >= START_TS:
        got = None
        for host in OKX_HOSTS:
            url = (f"https://{host}/api/v5/market/history-candles"
                   f"?instId={INST_ID}&bar={bar}&limit={PAGE}&after={after}")
            got = okx_get(op, url)
            if got and got.get("code") == "0":
                break
        if not got or got.get("code") != "0":
            fails += 1
            if fails >= 5:
                print("    ! 连续失败 5 次，提前结束该周期")
                break
            time.sleep(3)
            continue
        fails = 0
        rows = got.get("data") or []
        if not rows:
            print("    - 接口无更早数据，结束")
            break
        for r in rows:                      # OKX 返回倒序: [ts,o,h,l,c,vol,confirm]
            ts = int(r[0])
            if ts >= START_TS and ts not in collected:
                collected[ts] = {"ts": ts, "o": float(r[1]), "h": float(r[2]),
                                 "l": float(r[3]), "c": float(r[4]), "vol": float(r[5])}
        pages += 1
        if pages % 20 == 0:
            print(f"    … {pages} 页, 累计 {len(collected)} 根, 当前游标 {after}")
        oldest = min(int(r[0]) for r in rows)
        if oldest >= after:                 # 游标不再前进 → 到底
            break
        after = oldest
        time.sleep(SLEEP)

    print(f"[{bar}] 新拉 {len(collected)} 根 / {pages} 页")
    return existing, collected


def merge_and_save(bar: str, existing: list, older: dict):
    by_ts = {c["ts"]: c for c in existing}
    for ts, c in older.items():
        by_ts.setdefault(ts, c)
    merged = sorted(by_ts.values(), key=lambda c: c["ts"])
    out = os.path.join(HERE, f"BTC_2020_2026_{bar}.json")
    with open(out, "w", encoding="utf-8") as f:
        json.dump(merged, f, ensure_ascii=False, separators=(",", ":"))
    import datetime as dt
    s = dt.datetime.fromtimestamp(merged[0]["ts"] / 1000, dt.UTC)
    e = dt.datetime.fromtimestamp(merged[-1]["ts"] / 1000, dt.UTC)
    print(f"[{bar}] 合计 {len(merged)} 根 ({s:%Y-%m-%d} ~ {e:%Y-%m-%d}) → {os.path.basename(out)}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--bars", default="15m,30m,1H", help="逗号分隔: 15m,30m,1H")
    args = ap.parse_args()
    op = opener()
    for bar in [b.strip() for b in args.bars.split(",") if b.strip() in BARS]:
        existing, older = fetch_bar(op, bar)
        merge_and_save(bar, existing, older)


if __name__ == "__main__":
    main()
