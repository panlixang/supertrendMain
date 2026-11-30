# -*- coding: utf-8 -*-
"""拉取 OKX 2026 年至今的 SNDK / INTC K 线（15m/30m/1h），存到本目录。

用法（需代理，默认 http://127.0.0.1:10808，可用 OKX_PROXY 覆盖）:
    py fetch_okx_2026.py
产物: SNDK_2026_15m.json / SNDK_2026_30m.json / SNDK_2026_1H.json 及 INTC 同名，
格式与既有回测数据一致: [{"ts","o","h","l","c","vol"}, ...]（升序，confirm 根）。
"""
import os, sys, json, time, urllib.request

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

HERE = os.path.dirname(os.path.abspath(__file__))
PROXY = os.environ.get("OKX_PROXY", "http://127.0.0.1:10808")
START_MS = 1767225600000   # 2026-01-01 UTC（默认起始）
SYMS = ["SNDK-USDT-SWAP", "INTC-USDT-SWAP",
        "NVDA-USDT-SWAP", "TSLA-USDT-SWAP", "MU-USDT-SWAP",
        "GOOGL-USDT-SWAP", "AVGO-USDT-SWAP", "AMD-USDT-SWAP",
        "SKHYNIX-USDT-SWAP", "SPCX-USDT-SWAP", "CL-USDT-SWAP",
        "BTC-USDT-SWAP", "ETH-USDT-SWAP"]
START_OVERRIDES = {        # 个别标的更早的起始时间
    "BTC-USDT-SWAP": 1735689600000,   # 2025-01-01 UTC
    "ETH-USDT-SWAP": 1735689600000,   # 2025-01-01 UTC
}
NAME_OVERRIDES = {         # 文件名后缀（默认 2026）
    "BTC-USDT-SWAP": "2025_2026",
    "ETH-USDT-SWAP": "2025_2026",
}
BARS = {"15m": "15m", "30m": "30m", "1h": "1H"}
OUTNAME = {"15m": "15m", "30m": "30m", "1h": "1H"}


def opener():
    if PROXY:
        return urllib.request.build_opener(urllib.request.ProxyHandler(
            {"http": PROXY, "https": PROXY}))
    return urllib.request.build_opener(urllib.request.ProxyHandler({}))


def get(op, url, retries=5):
    last = None
    for i in range(retries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            return json.loads(op.open(req, timeout=20).read())
        except Exception as e:
            last = e
            time.sleep(1.0 * (i + 1))
    print(f"  请求失败(重试{retries}次后放弃该页): {last}")
    return None


def fetch(inst, bar, op, start_ms):
    """OKX history-candles 向旧翻页（after=更早于该 ts），从现在拉到 start_ms。"""
    out = {}
    end = None
    miss = 0
    total_pages = 0
    while True:
        url = (f"https://www.okx.com/api/v5/market/history-candles"
               f"?instId={inst}&bar={bar}&limit=100")
        if end:
            url += f"&after={end}"
        d = get(op, url)
        total_pages += 1
        if not d or d.get("code") != "0" or not d.get("data"):
            miss += 1
            if miss >= 3:
                break
            time.sleep(2)
            continue
        miss = 0
        rows = d["data"]           # 降序返回: [ts,o,h,l,c,vol,volCcy,volCcyQuote,confirm]
        for r in rows:
            ts = int(r[0])
            out[ts] = dict(ts=ts, o=float(r[1]), h=float(r[2]), l=float(r[3]),
                           c=float(r[4]), vol=float(r[5]) if len(r) > 5 else 0.0)
        oldest = min(int(r[0]) for r in rows)
        if oldest <= start_ms or len(rows) < 100:
            break
        end = oldest - 1
        if total_pages % 50 == 0:
            print(f"  {inst} {bar}: 已 {len(out)} 根（{time.strftime('%Y-%m-%d', time.gmtime(oldest/1000))}）")
        time.sleep(0.05)
    bars = [out[k] for k in sorted(out)]
    t0 = time.strftime("%Y-%m-%d", time.gmtime(bars[0]["ts"] / 1000)) if bars else "-"
    t1 = time.strftime("%Y-%m-%d", time.gmtime(bars[-1]["ts"] / 1000)) if bars else "-"
    print(f"[OK] {inst} {bar}: {len(bars)} 根  {t0} ~ {t1}  ({total_pages} 页)")
    return bars


def main():
    op = opener()
    for inst in SYMS:
        sym = inst.split("-")[0]
        start_ms = START_OVERRIDES.get(inst, START_MS)
        suffix = NAME_OVERRIDES.get(inst, "2026")
        for tf, bar in BARS.items():
            out = os.path.join(HERE, f"{sym}_{suffix}_{OUTNAME[tf]}.json")
            if os.path.exists(out):
                print(f"[跳过] {out} 已存在")
                continue
            bars = fetch(inst, bar, op, start_ms)
            if bars:
                json.dump(bars, open(out, "w", encoding="utf-8"))
                print(f"  -> {out}")
            time.sleep(0.3)


if __name__ == "__main__":
    main()
