# -*- coding: utf-8 -*-
"""把 AMD 1h 寻优配置同步到 47 服务器（形态识别页 /api/pattern/trade/symbols）。

配置（2026-11-30 本地数据寻优，1h 收益最高档，与 43 的 30m 档做 A/B 对比）:
  ST 12×4 | 闸门 atr_pctile 720×0.95 | TP1 3%/50% | sl=st 2% | 保本+ST跟踪
回测：全样本 +73.5% / OOS +15.4% / n=54 / 胜59% / PF 2.34 / dd 5.4% (PASS)
先备份 GET /api/pattern/trade/config，POST 后回读逐字段校验。
"""
import json
import sys
import time
import urllib.request

sys.stdout.reconfigure(encoding="utf-8")

HOST = "http://47.84.106.154:5174"
SYM = "AMD-USDT-SWAP"

FIELDS = dict(
    allow_tfs=["1h"],
    enabled=True,
    st_periods=12,
    st_multiplier=4.0,
    tp1_pct=3.0,
    tp1_ratio=50.0,
    exit_mode="single",
    sl_mode="st",
    sl_pct=2.0,
    move_sl_to_entry=True,
    trail_with_st=True,
    atr_pctile_gate=True,
    atr_pctile_max=0.95,
    atr_pctile_window=720,
)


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
    sm = {s["symbol"]: s for s in d["symbols"]}
    cur = sm.get(SYM)
    if not cur:
        print(f"! 47 上没有 {SYM}")
        return
    if cur.get("position"):
        print(f"! {SYM} 有持仓 {cur['position']}，本次中止——请先平仓或手动确认")
        return

    bpath = f"backend/_antichop_data/live_cfg_47_pattern_{time.strftime('%Y%m%d_%H%M%S')}.json"
    with open(bpath, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=1)
    print(f"[备份] 47 线上配置 -> {bpath}")

    print("\n[变更预览]")
    for k, v in FIELDS.items():
        if cur.get(k) != v:
            print(f"  {k}: {cur.get(k)} -> {v}")

    payload = dict(action="update", symbol=SYM)
    payload.update(FIELDS)
    r = post("/api/pattern/trade/symbols", payload)
    if not r.get("ok"):
        print(f"! 写入失败: {r}")
        return
    print("\n[写入] ok")

    time.sleep(1)
    d2 = get("/api/pattern/trade/config")
    sm2 = {s["symbol"]: s for s in d2["symbols"]}
    after = sm2.get(SYM, {})
    bad = [f"{k}: {after.get(k)} != {v}" for k, v in FIELDS.items() if after.get(k) != v]
    if bad:
        print("[校验] 不一致字段:", bad)
    else:
        print("[校验] 全部字段一致 ✓")
        print(f"  AMD 1h: ST {after['st_periods']}x{after['st_multiplier']} "
              f"gate {after['atr_pctile_window']}x{after['atr_pctile_max']} "
              f"TP1 {after['tp1_pct']}%/{after['tp1_ratio']}% "
              f"sl={after['sl_mode']} {after['sl_pct']}% enabled={after['enabled']}")


if __name__ == "__main__":
    main()
