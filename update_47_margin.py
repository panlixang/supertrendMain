# -*- coding: utf-8 -*-
"""47 服务器全部品种下单金额（margin_usdt，fixed 模式）统一改为 20 USDT。

流程：GET 备份当前配置 -> 逐品种 action=update 回写原值 + margin_usdt=20 -> 回读校验。
"""
import json
import sys
import time
import urllib.request

sys.stdout.reconfigure(encoding="utf-8")

HOST = "http://47.84.106.154:5174"
NEW_MARGIN = 20.0


def get(path):
    with urllib.request.urlopen(HOST + path, timeout=25) as r:
        return json.loads(r.read().decode())


def post(path, payload):
    req = urllib.request.Request(HOST + path,
                                 data=json.dumps(payload).encode("utf-8"),
                                 method="POST",
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=25) as r:
        return json.loads(r.read().decode())


def main():
    d = get("/api/pattern/trade/config")
    syms = d["symbols"]

    bpath = f"live_cfg_47_before_margin20_{time.strftime('%Y%m%d_%H%M%S')}.json"
    with open(bpath, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=1)
    print(f"[备份] 47 线上配置 -> {bpath}")

    for s in syms:
        sym = s["symbol"]
        if s.get("position"):
            print(f"! {sym} 有持仓，跳过")
            continue
        payload = dict(action="update", symbol=sym)
        for k, v in s.items():
            if k == "position":
                continue
            payload[k] = v
        old = payload.pop("margin_usdt", None)
        payload["margin_usdt"] = NEW_MARGIN
        payload["sizing_mode"] = "fixed"
        print(f"\n== {sym} margin_usdt: {old} -> {NEW_MARGIN} ==")
        r = post("/api/pattern/trade/symbols", payload)
        if not r.get("ok"):
            print(f"! 写入失败: {r}")

    time.sleep(1)
    d2 = get("/api/pattern/trade/config")
    sm2 = {x["symbol"]: x for x in d2["symbols"]}
    print("\n[回读校验]")
    all_ok = True
    for s in syms:
        sym = s["symbol"]
        a = sm2.get(sym)
        if not a:
            print(f"  {sym}: 不存在 ✗")
            all_ok = False
            continue
        diffs = [k for k, v in s.items() if k not in ("position", "margin_usdt") and a.get(k) != v]
        if diffs:
            print(f"  {sym}: 意外变动 {[(k, s.get(k), a.get(k)) for k in diffs]} ✗")
            all_ok = False
        elif a["margin_usdt"] != NEW_MARGIN:
            print(f"  {sym}: margin_usdt={a['margin_usdt']} != {NEW_MARGIN} ✗")
            all_ok = False
        else:
            print(f"  {sym}: margin_usdt={a['margin_usdt']} ✓ 其余字段一致")
    print("\n[完成]" if all_ok else "\n[存在失败项，请检查]")


if __name__ == "__main__":
    main()
