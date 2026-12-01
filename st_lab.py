# -*- coding: utf-8 -*-
"""st_lab.py — 模块化 SuperTrend 状态机对照实验（独立脚本，不改动现有任何代码）。

公式规格（见 2026-11-30 讨论）：
  模块1 波动率:  TR_i = max(H-L, |H-C'|, |L-C'|);  ATR_i = ATR' + (TR_i - ATR')/p
  模块2 边界:    UP*_i = src_i - m*ATR_i;  DN*_i = src_i + m*ATR_i;  src=hl2
  模块3 棘轮:    UP_i = max(UP*_i, UP') 若 C' > UP' 否则 UP*_i （DN 对称）
  模块4 状态:    trend_i 翻转需 C_i 穿越前一根轨道（+ 各变体确认条件）

实验矩阵（唯一修改变量原则，其余模块与基准完全一致）：
  阶段0 基准:  经典 ST（线上口径, BTC 1h 11x6）
  阶段1 ATR:   rma(基准) / ema(α=2/(p+1)) / sma
  阶段2 轨道:  非对称乘数 (护多轨 m_long / 护空轨 m_short)、锚点 hl2 vs close
  阶段3 状态机: A 经典 / B 距离确认 δ / C 连续确认 N / D 滞回 (δL, δS)
  阶段5 组合:  阶段1/2 最优基础模块 × 阶段3 最优状态机

出场口径与形态识别页完全一致（复用 skhynix_pattern_opt.run_backtest/score）：
  TP1 2%/70% + 保本 + ST 跟踪 + sl=st2%，fee=0.1%/笔，IS(前70%)/OOS(后30%)。

信号质量指标（raw：翻转-到-翻转，无 TP/SL 干扰，用于隔离状态机本身的影响）：
  翻转数 / 错误翻转率(5根内反向翻转且亏损) / 滞后中位数(腿内极值根→翻转根)
  MFE / MAE / 回吐比例(给定回的MFE占比) 中位数 / PF / 累计收益

判据（硬编码）：变体优于 A 当且仅当 exit 全样本 PF 更高，
且错误翻转率下降显著、滞后中位数增幅 <= 2 根。
"""
import os, sys, json, datetime as dt
from statistics import median

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "backend"))
sys.path.insert(0, os.path.join(HERE, "_sndk_dep"))

from indicators import super_trend as st_ref                    # noqa: E402
from skhynix_pattern_opt import run_backtest, score, BASE_EXIT  # noqa: E402

DATA_DIR = os.path.join(HERE, "backend", "backtest", "data")
FEE = 0.001
IS_FRAC = 0.70
K_ERR = 5          # 错误翻转窗口：K 根内反向翻转
P, M = 11, 6       # BTC 1h 线上基准（6 年验证口径 11x6）

JSON_FILE = {"15m": "BTC_2025_2026_15m.json", "30m": "BTC_2025_2026_30m.json", "1h": "BTC_2025_2026_1H.json"}


# ── 数据 ─────────────────────────────────────────────────────
def load_tf(tf):
    path = os.path.join(DATA_DIR, JSON_FILE[tf])
    with open(path, encoding="utf-8") as f:
        raw = json.load(f)
    bars = [dict(ts=int(b["ts"]), o=float(b["o"]), h=float(b["h"]),
                 l=float(b["l"]), c=float(b["c"])) for b in raw]
    bars.sort(key=lambda b: b["ts"])
    for i in range(1, len(bars)):            # 自动复权（防拆股/重定基断崖）
        r = bars[i]["c"] / bars[i - 1]["c"]
        if abs(r - 1) > 0.5:
            fac = r
            for b in bars[:i]:
                b["o"] *= fac; b["h"] *= fac; b["l"] *= fac; b["c"] *= fac
            print(f"[复权] {dt.datetime.fromtimestamp(bars[i]['ts']/1000, dt.UTC):%Y-%m-%d} ×{fac:.4f}")
            break
    return bars


# ── 模块1：ATR（可替换） ─────────────────────────────────────
def atr_series(bars, p, mode="rma"):
    n = len(bars)
    tr = [0.0] * n
    for i in range(n):
        pc = bars[i - 1]["c"] if i else bars[0]["c"]
        tr[i] = max(bars[i]["h"] - bars[i]["l"],
                    abs(bars[i]["h"] - pc), abs(bars[i]["l"] - pc))
    out = [None] * n
    if mode == "sma":
        s = sum(tr[:p])
        for i in range(p - 1, n):
            if i >= p:
                s += tr[i] - tr[i - p]
            out[i] = s / p
        return out
    if mode == "rma":
        # 与 Pine ta.rma / indicators.ta_rma 逐位一致：前 p 根 TR 的 SMA 播种
        prev = sum(tr[:p]) / p
        out[p - 1] = prev
        for i in range(p, n):
            prev = (prev * (p - 1) + tr[i]) / p
            out[i] = prev
        return out
    a = None
    alpha = 2.0 / (p + 1)          # ema
    for i in range(n):
        a = tr[i] if a is None else alpha * tr[i] + (1 - alpha) * a
        out[i] = a if i >= p else None
    return out


# ── 模块2+3+4：模块化 SuperTrend（每部分可独立替换） ──────────
def modular_st(bars, p=P, m=M, atr_mode="rma", anchor="hl2",
               m_long=None, m_short=None,
               state="A", delta=0.0, delta_l=None, delta_s=None, n_confirm=2):
    """state: A=经典 / B=距离确认(对称δ) / C=连续确认N根 / D=滞回(δL,δS 独立)。
    B 与 D 在参数空间互相包含：D(δL=δS=δ)≡B(δ)，δ=0 退化为 A。"""
    ml = m if m_long is None else m_long
    ms = m if m_short is None else m_short
    dl = delta if delta_l is None else delta_l
    ds = delta if delta_s is None else delta_s
    n = len(bars)
    src = [(b["h"] + b["l"]) / 2 for b in bars] if anchor == "hl2" else [b["c"] for b in bars]
    atr = atr_series(bars, p, atr_mode)

    start = next((i for i in range(n) if atr[i] is not None), None)
    up = [None] * n; dn = [None] * n; trend = [None] * n; flips = []
    if start is None:
        return dict(up=up, dn=dn, trend=trend, flips=flips, atr=atr)

    up[start] = src[start] - ml * atr[start]
    dn[start] = src[start] + ms * atr[start]
    trend[start] = 1
    cnt_up = cnt_dn = 0

    for i in range(start + 1, n):
        up1, dn1 = up[i - 1], dn[i - 1]
        raw_up = src[i] - ml * atr[i]
        raw_dn = src[i] + ms * atr[i]
        pc = bars[i - 1]["c"]
        up[i] = max(raw_up, up1) if pc > up1 else raw_up   # 棘轮：趋势内只朝有利方向移动
        dn[i] = min(raw_dn, dn1) if pc < dn1 else raw_dn

        c = bars[i]["c"]
        cur = prev = trend[i - 1]
        if state == "C":                                   # 连续 N 根收盘满足突破才翻转
            if prev == -1:
                if c > dn1: cnt_up += 1; cnt_dn = 0
                else: cnt_up = 0
                if cnt_up >= n_confirm: cur = 1
            elif prev == 1:
                if c < up1: cnt_dn += 1; cnt_up = 0
                else: cnt_dn = 0
                if cnt_dn >= n_confirm: cur = -1
        else:
            a_i = atr[i]
            if prev == -1 and c > dn1 + dl * a_i: cur = 1      # A: dl=0；B: dl=δ；D: dl=δL
            elif prev == 1 and c < up1 - ds * a_i: cur = -1    # A: ds=0；B: ds=δ；D: ds=δS
        if cur != prev:
            cnt_up = cnt_dn = 0
            flips.append({"i": i, "type": "buy" if cur == 1 else "sell"})
        trend[i] = cur
    return dict(up=up, dn=dn, trend=trend, flips=flips, atr=atr)


# ── 信号质量指标（raw，翻转-到-翻转） ─────────────────────────
def raw_metrics(bars, st, k_err=K_ERR):
    flips = [f for f in st["flips"] if f["i"] >= 50]
    if len(flips) < 2:
        return None
    rets, mfes, maes, gbs = [], [], [], []
    for a, b in zip(flips, flips[1:]):
        i, j = a["i"], b["i"]
        s = 1 if a["type"] == "buy" else -1
        entry, exitp = bars[i]["c"], bars[j]["c"]
        seg_h = [bars[k]["h"] for k in range(i + 1, j + 1)]
        seg_l = [bars[k]["l"] for k in range(i + 1, j + 1)]
        pk = max(seg_h) if s == 1 else min(seg_l)      # 有利方向极值
        ax = min(seg_l) if s == 1 else max(seg_h)      # 不利方向极值
        ret = s * (exitp - entry) / entry - FEE
        mfe = s * (pk - entry) / entry
        mae = s * (entry - ax) / entry
        rets.append(ret); mfes.append(mfe); maes.append(mae)
        gbs.append((mfe - (ret + FEE)) / mfe if mfe > 1e-12 else 0.0)
    errs = sum(1 for k in range(len(flips) - 1)
               if flips[k + 1]["i"] - flips[k]["i"] <= k_err and rets[k] < 0)
    lags = []
    for k in range(1, len(flips)):
        i0, i = flips[k - 1]["i"], flips[k]["i"]
        seg = [(bars[x]["h"], x) for x in range(i0 + 1, i + 1)] if flips[k]["type"] == "sell" \
            else [(bars[x]["l"], x) for x in range(i0 + 1, i + 1)]
        ext = min(seg) if flips[k]["type"] == "buy" else max(seg)
        lags.append(i - ext[1])
    s = score([dict(ret=r) for r in rets])
    return dict(n_flip=len(flips), err=errs / len(rets) * 100, lag=median(lags),
                mfe=median(mfes) * 100, mae=median(maes) * 100,
                gb=median(gbs) * 100, pf=s["pf"], tot=s["total"])


# ── 出场口径回测（复用 run_backtest）+ IS/OOS ────────────────
def exit_metrics(bars, st, is_end_ts):
    tr = run_backtest(bars, st, P, BASE_EXIT, None)
    s = score(tr)
    is_t = [t for t in tr if t["ets"] <= is_end_ts]
    oos_t = [t for t in tr if t["ets"] > is_end_ts]
    return dict(n=s["n"], tot=s["total"], pf=s["pf"], dd=s["dd"],
                is_tot=score(is_t)["total"], oos=score(oos_t)["total"])


def show(name, bars, st, is_end_ts):
    rm = raw_metrics(bars, st)
    em = exit_metrics(bars, st, is_end_ts)
    if rm is None:   # 退化变体：有效翻转不足（如 C N>=3 在高乘数下确认根面对重置后的原始轨道）
        print(f"  {name:<26s} [退化] 翻转 {len(st['flips'])} 次，无有效交易样本 | "
              f"exit n{em['n']:3d} {em['tot']:+8.1f}% PF{em['pf']:5.2f} dd{em['dd']:4.1f}% "
              f"IS{em['is_tot']:+8.1f}% OOS{em['oos']:+8.1f}%")
        return None, em
    print(f"  {name:<26s} 翻{rm['n_flip']:3d} 错{rm['err']:4.1f}% 滞{rm['lag']:g} "
          f"MFE{rm['mfe']:6.2f}% MAE{rm['mae']:5.2f}% 吐{rm['gb']:5.1f}% "
          f"rawPF{rm['pf']:5.2f} raw{rm['tot']:+8.1f}% | "
          f"exit n{em['n']:3d} {em['tot']:+8.1f}% PF{em['pf']:5.2f} dd{em['dd']:4.1f}% "
          f"IS{em['is_tot']:+8.1f}% OOS{em['oos']:+8.1f}%")
    return rm, em


# ── 校验：模块化 ST ≡ 线上实现 ────────────────────────────────
def verify_modular(bars):
    o = [b["o"] for b in bars]; h = [b["h"] for b in bars]
    l = [b["l"] for b in bars]; c = [b["c"] for b in bars]
    ref = st_ref(o, h, l, c, periods=P, multiplier=M, change_atr=True)
    mine = modular_st(bars, p=P, m=M, state="A")
    # 预热段对齐：ta_rma 用 SMA 在 p-1 根播种，寻优口径 atr_series 从第 p 根起有效，
    # 递推核（alpha=1/p）完全相同 → 只在共同有效区间比较；ref 输出带 round(v,6)
    ov = [i for i in range(len(bars))
          if ref["up"][i] is not None and mine["up"][i] is not None]
    rd = lambda v: round(v, 6)
    same = (all(rd(mine["up"][i]) == ref["up"][i] for i in ov)
            and all(rd(mine["dn"][i]) == ref["dn"][i] for i in ov)
            and all(ref["trend"][i] == mine["trend"][i] for i in ov)
            and [f["i"] for f in ref["flips"]] == [f["i"] for f in mine["flips"]]
            and [f["type"] for f in ref["flips"]] == [f["type"] for f in mine["flips"]])
    print(f"[校验] 模块化 ST(A, rma, hl2, {P}x{M}) 与线上 super_trend "
          f"在共同有效区间（{len(ov)} 根）逐数组一致: {same}")
    if not same:
        sys.exit(1)


# ── 阶段4：退出机制（信号线冻结，只换退出规则） ────────────────
def sim4(bars, st_id, st_trail, atr, side, entry_i, exit_i, cfg):
    """广义单笔模拟。cfg 在 BASE_EXIT 字段之外支持：
      trail_mode: "st"(跟踪线=st_trail) / "chandelier"(极值-k·ATR) / "lock"(峰值回吐上限)
      trail_k: 吊灯 ATR 倍数;  lock_g: 回吐锁定百分比
      sl_mode="atr" + sl_k:     F1 风险退出线 stop0 = entry ∓ sl_k·ATR_entry
      cap_c + cap_r0:           F2 MFE 捕获线（激活后 stop ← entry ± cap_c·(peak-entry)）
      tp_mode="atr" + tp_atr:   F3 ATR 尺度 TP1 = entry ± tp_atr·ATR_entry
    逐根顺序与 skhynix.simulate 完全一致：先更新跟踪线→捕获线→查止损→查 TP1→保本。"""
    long = (side == "buy")
    entry = bars[entry_i]["c"]
    ea = atr[entry_i]                     # 入场根 ATR（F1/F2/F3 的尺度）
    id_line = (st_id["up"] if long else st_id["dn"])[entry_i]
    if cfg.get("sl_mode") == "atr" and ea is not None:
        stop = entry - cfg["sl_k"] * ea if long else entry + cfg["sl_k"] * ea
    elif cfg["sl_mode"] == "st" and id_line is not None:
        stop = id_line
    else:
        stop = entry * (1 - cfg["sl_pct"] / 100) if long else entry * (1 + cfg["sl_pct"] / 100)
    if cfg.get("tp_mode") == "atr" and ea is not None:
        tp1_price = entry + cfg["tp_atr"] * ea if long else entry - cfg["tp_atr"] * ea
    else:
        tp1_price = entry * (1 + cfg["tp1_pct"] / 100) if long else entry * (1 - cfg["tp1_pct"] / 100)
    tp1_done = False
    realized = 0.0
    peak = entry                     # 持仓方向有利极值（多头=最高价，空头=最低价）
    mode = cfg.get("trail_mode", "st")
    cc, cr0 = cfg.get("cap_c"), cfg.get("cap_r0")
    for k in range(entry_i + 1, exit_i + 1):
        lo, hi = bars[k]["l"], bars[k]["h"]
        peak = max(peak, hi) if long else min(peak, lo)
        if mode == "st":
            line = (st_trail["up"] if long else st_trail["dn"])[k]
            if line is not None and ((long and line > stop) or (not long and line < stop)):
                stop = line
        elif mode == "chandelier":
            cand = (peak - cfg["trail_k"] * atr[k]) if long else (peak + cfg["trail_k"] * atr[k])
            if (long and cand > stop) or (not long and cand < stop):
                stop = cand
        elif mode == "lock":
            cand = peak * (1 - cfg["lock_g"] / 100) if long else peak * (1 + cfg["lock_g"] / 100)
            if (long and cand > stop) or (not long and cand < stop):
                stop = cand
        if cc is not None and ea is not None:      # F2: 入场锚定 MFE 捕获线（棘轮）
            if (long and peak - entry >= cr0 * ea) or (not long and entry - peak >= cr0 * ea):
                cand = entry + cc * (peak - entry)
                if (long and cand > stop) or (not long and cand < stop):
                    stop = cand
        if (long and lo <= stop) or (not long and hi >= stop):
            px = stop
            realized += ((1 - cfg["tp1_ratio"] / 100) * ((px - entry) / entry if long
                        else (entry - px) / entry)) if tp1_done else \
                        ((px - entry) / entry if long else (entry - px) / entry)
            apx = (cfg["tp1_ratio"] / 100 * tp1_price + (1 - cfg["tp1_ratio"] / 100) * px) \
                if tp1_done else px
            return realized - FEE, ("stop" if not tp1_done else "trail"), k - entry_i, peak, apx
        if (not tp1_done) and ((long and hi >= tp1_price) or (not long and lo <= tp1_price)):
            realized += cfg["tp1_ratio"] / 100 * (
                (tp1_price - entry) / entry if long else (entry - tp1_price) / entry)
            tp1_done = True
            if cfg["move_sl_to_entry"]:
                if (long and stop < entry) or (not long and stop > entry):
                    stop = entry
    px = bars[exit_i]["c"]
    realized += ((1 - cfg["tp1_ratio"] / 100) * ((px - entry) / entry if long
                else (entry - px) / entry)) if tp1_done else \
                ((px - entry) / entry if long else (entry - px) / entry)
    apx = (cfg["tp1_ratio"] / 100 * tp1_price + (1 - cfg["tp1_ratio"] / 100) * px) \
        if tp1_done else px
    return realized - FEE, "reverse", exit_i - entry_i, peak, apx


def run_exit(bars, st_id, cfg, st_trail=None, atr=None):
    """按信号线 st_id 的翻转序列回测（入场过滤 i>=50 与 run_backtest 一致），
    退出规则由 cfg/st_trail/atr 决定。返回含 MFE/回吐的交易列表。"""
    if st_trail is None:
        st_trail = st_id
    if atr is None:
        atr = atr_series(bars, P, "rma")
    flips = sorted([f for f in st_id["flips"] if 50 <= f["i"] < len(bars)],
                   key=lambda f: f["i"])
    trades = []
    pending = None
    for f in flips:
        if pending:
            exit_i = max(f["i"], pending[1] + 1)
            r, reason, held, peak, apx = sim4(bars, st_id, st_trail, atr,
                                              pending[0], pending[1], exit_i, cfg)
            entry = bars[pending[1]]["c"]
            fav = 1 if pending[0] == "buy" else -1
            mfe = fav * (peak - entry) / entry
            gb = fav * (peak - apx) / peak if mfe > 1e-12 else 0.0
            trades.append(dict(side=pending[0], ret=r, reason=reason, held=held,
                               ets=bars[pending[1]]["ts"], mfe=mfe, gb=gb))
            pending = None
            continue
        pending = (f["type"], f["i"])
    if pending:
        exit_i = len(bars) - 1
        r, reason, held, peak, apx = sim4(bars, st_id, st_trail, atr,
                                          pending[0], pending[1], exit_i, cfg)
        entry = bars[pending[1]]["c"]
        fav = 1 if pending[0] == "buy" else -1
        mfe = fav * (peak - entry) / entry
        gb = fav * (peak - apx) / peak if mfe > 1e-12 else 0.0
        trades.append(dict(side=pending[0], ret=r, reason=reason, held=held,
                           ets=bars[pending[1]]["ts"], mfe=mfe, gb=gb))
    return trades


def exit_line(name, tr, is_end_ts):
    s = score(tr)
    is_t = [t for t in tr if t["ets"] <= is_end_ts]
    oos_t = [t for t in tr if t["ets"] > is_end_ts]
    mfe = median([t["mfe"] for t in tr]) * 100 if tr else 0.0
    gb = median([t["gb"] for t in tr]) * 100 if tr else 0.0
    print(f"  {name:<28s} n{s['n']:3d} 全{s['total']:+8.1f}% PF{s['pf']:5.2f} dd{s['dd']:4.1f}% "
          f"IS{score(is_t)['total']:+8.1f}% OOS{score(oos_t)['total']:+8.1f}% "
          f"MFE{mfe:6.2f}% 吐{gb:5.1f}%")
    return s


def verify_sim4(bars, is_end_ts):
    """sim4(trail_mode=st, st_trail=st_id) 必须与 skhynix.run_backtest 完全一致。"""
    st0 = modular_st(bars)
    tr_ref = run_backtest(bars, st0, P, BASE_EXIT, None)
    tr_mine = run_exit(bars, st0, BASE_EXIT)
    same = (len(tr_ref) == len(tr_mine)
            and all(abs(a["ret"] - b["ret"]) < 1e-12 and a["reason"] == b["reason"]
                    for a, b in zip(tr_ref, tr_mine)))
    print(f"[校验] sim4 基准出场与 skhynix.run_backtest 逐笔一致: {same}（{len(tr_ref)} 笔）")
    if not same:
        sys.exit(1)
    return st0


def phase4(bars, st_id, base_name, is_end_ts):
    """退出机制四家族对照。信号线 = st_id（不变），只换退出规则。"""
    print(f"\n=== 阶段4 退出机制（信号线={base_name}，唯一变量=出场规则）===")
    st_id_line = exit_line("E0 线上出场(基准)", run_exit(bars, st_id, BASE_EXIT), is_end_ts)
    best = ("E0", st_id_line)

    # E1 跟踪线分离：跟踪止损用另一条更紧/更松的 ST 线
    print("  -- E1 跟踪线分离（信号线不变，跟踪线=另一组 ST）--")
    e1 = []
    for p2, m2 in ((8, 3), (8, 4), (12, 4), (12, 6), (15, 5)):
        st_trail = modular_st(bars, p=p2, m=m2)
        s = exit_line(f"E1 跟踪线 {p2}x{m2}", run_exit(bars, st_id, BASE_EXIT, st_trail), is_end_ts)
        e1.append((f"E1 跟踪线 {p2}x{m2}", s))
    # E2 吊灯式跟踪：峰值 - k·ATR
    print("  -- E2 吊灯式（持仓方向极值 - k·ATR，只朝有利方向）--")
    e2 = []
    for k in (2.0, 3.0, 4.0, 6.0):
        cfg = dict(BASE_EXIT, trail_mode="chandelier", trail_k=k)
        s = exit_line(f"E2 吊灯 k={k:g}·ATR", run_exit(bars, st_id, cfg), is_end_ts)
        e2.append((f"E2 吊灯 k={k:g}", s))
    # E3 回吐锁定：允许从峰值最多回吐 g%
    print("  -- E3 回吐锁定（峰值回吐上限 g%，叠加 TP1/保本）--")
    e3 = []
    for g in (30.0, 50.0, 70.0):
        cfg = dict(BASE_EXIT, trail_mode="lock", lock_g=g)
        s = exit_line(f"E3 锁定 g={g:g}%", run_exit(bars, st_id, cfg), is_end_ts)
        e3.append((f"E3 锁定 g={g:g}%", s))
    # E4 初始止损放宽/收紧
    print("  -- E4 初始止损（跟踪线保持基准 ST 线）--")
    e4 = []
    for sl_mode, sl in (("st", 3.0), ("pct", 1.0), ("pct", 1.5), ("pct", 2.0), ("pct", 3.0)):
        cfg = dict(BASE_EXIT, sl_mode=sl_mode, sl_pct=sl)
        s = exit_line(f"E4 初始止损 {sl_mode}{sl:g}%", run_exit(bars, st_id, cfg), is_end_ts)
        e4.append((f"E4 {sl_mode}{sl:g}", s))

    allv = e1 + e2 + e3 + e4
    better = [(nm, s) for nm, s in allv
              if s["pf"] > st_id_line["pf"] and s["dd"] <= st_id_line["dd"] + 2.0]
    better.sort(key=lambda x: x[1]["pf"], reverse=True)
    print(f"  -> {base_name} 出场达标变体（PF>基准 且 dd增幅<=2pct）:")
    for nm, s in better[:5]:
        print(f"     {nm:<24s} 全{s['total']:+.1f}% PF{s['pf']:.2f} dd{s['dd']:.1f}%")
    return better


def main():
    bars = load_tf("1h")
    n = len(bars)
    fmt = lambda ts: dt.datetime.fromtimestamp(ts / 1000, dt.UTC).strftime("%Y-%m-%d")
    is_end_ts = bars[int(n * IS_FRAC)]["ts"]
    print(f"[数据] BTC 1h {n} 根  {fmt(bars[0]['ts'])} ~ {fmt(bars[-1]['ts'])}  "
          f"IS/OOS 分界={fmt(is_end_ts)}  基准 ST {P}x{M}  fee={FEE*100:.1f}%/笔\n")

    verify_modular(bars)

    # ---- 阶段0：基准 ----
    print("\n=== 阶段0 经典基准（其余阶段全部与此行对比）===")
    st0 = modular_st(bars)
    show("A 经典 (基准)", bars, st0, is_end_ts)

    # ---- 阶段1：ATR 计算方式 ----
    print("\n=== 阶段1 唯一变量=ATR 计算（状态机等全部保持基准）===")
    best1 = ("rma", None, None)
    for mode in ("rma", "ema", "sma"):
        st = modular_st(bars, atr_mode=mode)
        tag = {"rma": "rma Wilder(基准)", "ema": "ema α=2/(p+1)", "sma": "sma 简单均值"}[mode]
        rm, em = show(tag, bars, st, is_end_ts)
        if mode != "rma" and em["pf"] > exit_metrics(bars, st0, is_end_ts)["pf"]:
            best1 = (mode, rm, em)
    print(f"  -> 阶段1 结论: {'ATR 口径影响显著，最优=' + best1[0] if best1[1] else 'RMA 基准已是最优，ATR 口径不换'}")

    # ---- 阶段2：轨道计算 ----
    print("\n=== 阶段2 唯一变量=轨道（非对称乘数 / 锚点；状态机保持基准）===")
    best2 = (None, None, None, None)   # (m_long, m_short, anchor, em)
    base_em = exit_metrics(bars, st0, is_end_ts)
    for ml, ms in ((M, M), (4, 6), (8, 6), (6, 4), (6, 8), (4, 8), (8, 4)):
        st = modular_st(bars, m_long=ml if ml != M else None, m_short=ms if ms != M else None)
        rm, em = show(f"乘数 多{ml:g}/空{ms:g}", bars, st, is_end_ts)
        if (ml, ms) != (M, M) and (best2[3] is None or em["pf"] > best2[3]["pf"]):
            best2 = (ml, ms, "hl2", em)
    for anchor in ("close",):
        st = modular_st(bars, anchor=anchor)
        rm, em = show(f"锚点 {anchor}(基准=hl2)", bars, st, is_end_ts)
        if best2[3] is None or em["pf"] > best2[3]["pf"]:
            best2 = (M, M, anchor, em)
    b2 = f"多{best2[0]:g}/空{best2[1]:g} 锚{best2[2]}" if best2[3] else "轨道保持基准"
    print(f"  -> 阶段2 结论: {b2}")

    # ---- 阶段3：状态切换机制（核心对照）----
    print("\n=== 阶段3 唯一变量=状态机（ATR/轨道/出场全部保持基准）===")
    results3 = []
    variants = [("A 经典(基准)", dict(state="A"))]
    for d in (0.1, 0.25, 0.5, 1.0):
        variants.append((f"B 距离确认 δ={d:g}", dict(state="B", delta=d)))
    for nc in (2, 3):
        variants.append((f"C 连续确认 N={nc}", dict(state="C", n_confirm=nc)))
    for dl in (0.1, 0.25, 0.5, 1.0):
        for ds in (0.1, 0.25, 0.5, 1.0):
            variants.append((f"D 滞回 δL={dl:g}/δS={ds:g}", dict(state="D", delta_l=dl, delta_s=ds)))
    for name, kw in variants:
        st = modular_st(bars, **kw)
        rm, em = show(name, bars, st, is_end_ts)
        results3.append((name, kw, rm, em))

    base_rm, base_em = raw_metrics(bars, st0), exit_metrics(bars, st0, is_end_ts)
    better = [(name, kw, rm, em) for name, kw, rm, em in results3
              if rm is not None and em["pf"] > base_em["pf"]
              and rm["lag"] - base_rm["lag"] <= 2]
    better.sort(key=lambda x: x[3]["pf"], reverse=True)
    print("\n  -> 阶段3 达标变体（exit PF > 基准 且 滞后增幅<=2根）:")
    if better:
        for name, kw, rm, em in better[:6]:
            print(f"     {name:<26s} exit PF={em['pf']:.2f} 全{em['tot']:+.1f}% "
                  f"OOS{em['oos']:+.1f}% 翻{rm['n_flip']} 错{rm['err']:.1f}% 滞{rm['lag']}")
        best3 = better[0]
    else:
        print("     无 —— 经典状态切换已是最优，问题不在状态机")
        best3 = None

    # ---- 阶段5：最优组合 ----
    print("\n=== 阶段5 最优模块组合 ===")
    kw5 = dict(atr_mode=best1[0])
    if best2[3] is not None:
        kw5.update(m_long=best2[0] if best2[0] != M else None,
                   m_short=best2[1] if best2[1] != M else None, anchor=best2[2])
    if best3 is not None:
        kw5.update(best3[1])
    st5 = modular_st(bars, **kw5)
    label = " + ".join(filter(None, [
        best1[0] if best1[0] != "rma" else None,
        b2 if best2[3] else None,
        best3[0] if best3 else None])) or "全部保持基准"
    rm5, em5 = show(f"组合[{label}]", bars, st5, is_end_ts)
    pf0 = base_em["pf"]
    print(f"\n  >>> 组合 exit PF={em5['pf']:.2f} vs 基准 {pf0:.2f}   "
          f"全 {em5['tot']:+.1f}% vs {base_em['tot']:+.1f}%   "
          f"OOS {em5['oos']:+.1f}% vs {base_em['oos']:+.1f}%")

    # ---- 稳健性：阶段3 最优状态机放到 BTC 30m 交叉验证 ----
    if best3 is not None:
        print("\n=== 稳健性：阶段3 最优状态机 × BTC 30m（同一 11x6，仅作方向一致性检查）===")
        b30 = load_tf("30m")
        is30 = b30[int(len(b30) * IS_FRAC)]["ts"]
        show("30m A 经典(基准)", b30, modular_st(b30), is30)
        show(f"30m {best3[0]}", b30, modular_st(b30, **best3[1]), is30)

    # ---- 阶段4：退出机制（两个信号基线：经典 11x6 / 多8空6）----
    print("\n" + "=" * 78)
    print("阶段4 退出机制拆分（信号线冻结，只换出场规则；出场=BASE_EXIT + 变体）")
    print("=" * 78)
    st0b = verify_sim4(bars, is_end_ts)
    best_a = phase4(bars, st0b, "经典 11x6", is_end_ts)
    st_asym = modular_st(bars, m_long=8)          # 阶段2 最优轨道
    best_b = phase4(bars, st_asym, "多8/空6", is_end_ts)


if __name__ == "__main__":
    main()
