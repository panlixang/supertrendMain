# -*- coding: utf-8 -*-
"""把 5 个品种的寻优配置批量同步到 47 服务器，与 43 做 A/B 对比（43/47 各跑不同周期）。

47 上已存在 -> update；不存在 -> add。全部 enabled=True（用户确认实盘跑对比）。
写入前整体备份 GET /api/pattern/trade/config；逐品种写入后回读校验。

品种与配置（2026-11-30 各票三周期寻优，1.md）：
  NVDA 1h（替换 47 上在跑的默认参数亏损档）: ST 12×4 | 闸门 480×0.85 | TP1 2%/50% | sl=st 2%
      回测 全 +33.8% / OOS +8.6% / PF 1.92 / dd 3.8%
  MU   30m（43 跑 1h）: ST 12×5 | 闸门 480×0.85 | TP1 1.5%/50% | sl=st 2%
      回测 全 +55.6% / OOS +16.8% / PF 2.08 / dd 8.3%
  TSLA 1h（43 跑 30m）: ST 12×3 | 闸门 480×0.90 | TP1 3%/50% | sl=pct 1.5%
      回测 全 +61.2% / OOS +9.8% / PF 2.27 / dd 7.0%
  SNDK 15m（43 跑 30m）: ST 20×6 | 闸门 960×0.90 | TP1 2%/50% | sl=st 2%
      回测 全 +156.7% / OOS +34.5% / PF 2.35 / dd 10.1%
  INTC 15m（43 跑 30m）: ST 12×4 | 闸门 480×0.85 | TP1 3%/50% | sl=st 2%
      回测 全 +82.7% / OOS +49.2% / PF 1.47 / dd 10.3%
"""
import json
import sys
import time
import urllib.request

sys.stdout.reconfigure(encoding="utf-8")

HOST = "http://47.84.106.154:5174"

JOBS = [
    dict(symbol="NVDA-USDT-SWAP",
         fields=dict(allow_tfs=["1h"], enabled=True, st_periods=12, st_multiplier=4.0,
                     tp1_pct=2.0, tp1_ratio=50.0, exit_mode="single", sl_mode="st", sl_pct=2.0,
                     move_sl_to_entry=True, trail_with_st=True,
                     atr_pctile_gate=True, atr_pctile_max=0.85, atr_pctile_window=480)),
    dict(symbol="MU-USDT-SWAP",
         fields=dict(allow_tfs=["30m"], enabled=True, st_periods=12, st_multiplier=5.0,
                     tp1_pct=1.5, tp1_ratio=50.0, exit_mode="single", sl_mode="st", sl_pct=2.0,
                     move_sl_to_entry=True, trail_with_st=True,
                     atr_pctile_gate=True, atr_pctile_max=0.85, atr_pctile_window=480)),
    dict(symbol="TSLA-USDT-SWAP",
         fields=dict(allow_tfs=["1h"], enabled=True, st_periods=12, st_multiplier=3.0,
                     tp1_pct=3.0, tp1_ratio=50.0, exit_mode="single", sl_mode="pct", sl_pct=1.5,
                     move_sl_to_entry=True, trail_with_st=True,
                     atr_pctile_gate=True, atr_pctile_max=0.90, atr_pctile_window=480)),
    dict(symbol="SNDK-USDT-SWAP",
         fields=dict(allow_tfs=["15m"], enabled=True, st_periods=20, st_multiplier=6.0,
                     tp1_pct=2.0, tp1_ratio=50.0, exit_mode="single", sl_mode="st", sl_pct=2.0,
                     move_sl_to_entry=True, trail_with_st=True,
                     atr_pctile_gate=True, atr_pctile_max=0.90, atr_pctile_window=960)),
    dict(symbol="INTC-USDT-SWAP",
         fields=dict(allow_tfs=["15m"], enabled=True, st_periods=12, st_multiplier=4.0,
                     tp1_pct=3.0, tp1_ratio=50.0, exit_mode="single", sl_mode="st", sl_pct=2.0,
                     move_sl_to_entry=True, trail_with_st=True,
                     atr_pctile_gate=True, atr_pctile_max=0.85, atr_pctile_window=480)),
]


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

    bpath = f"backend/_antichop_data/live_cfg_47_pattern_{time.strftime('%Y%m%d_%H%M%S')}.json"
    with open(bpath, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=1)
    print(f"[备份] 47 线上配置 -> {bpath}")

    for job in JOBS:
        sym, fields = job["symbol"], job["fields"]
        cur = sm.get(sym)
        if cur and cur.get("position"):
            print(f"! {sym} 有持仓，跳过——请先平仓")
            continue
        action = "update" if cur else "add"
        print(f"\n== {sym}（{action}）==")
        if cur:
            for k, v in fields.items():
                if cur.get(k) != v:
                    print(f"  {k}: {cur.get(k)} -> {v}")
        payload = dict(action=action, symbol=sym)
        payload.update(fields)
        r = post("/api/pattern/trade/symbols", payload)
        if not r.get("ok"):
            print(f"! 写入失败: {r}")
            continue

    time.sleep(1)
    d2 = get("/api/pattern/trade/config")
    sm2 = {s["symbol"]: s for s in d2["symbols"]}
    print("\n[回读校验]")
    all_ok = True
    for job in JOBS:
        sym, fields = job["symbol"], job["fields"]
        after = sm2.get(sym)
        if not after:
            print(f"  {sym}: 不存在 ✗")
            all_ok = False
            continue
        bad = [f"{k}: {after.get(k)} != {v}" for k, v in fields.items() if after.get(k) != v]
        if bad:
            print(f"  {sym}: 不一致 {bad} ✗")
            all_ok = False
        else:
            print(f"  {sym}: 一致 ✓ enabled={after.get('enabled')}")
    print("\n[完成]" if all_ok else "\n[存在失败项，请检查]")


if __name__ == "__main__":
    main()
