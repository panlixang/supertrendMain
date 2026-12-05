# -*- coding: utf-8 -*-
"""双月自动寻优流水线（每逢单数月最后一天执行：1/3/5/7/9/11 月末，下一次 2027-01-31）。

流程:
  1. 日期闸门: 计划任务每天 09:00 触发本脚本, 仅在单数月最后一天真正执行,
     其他日子直接退出（留一行检查记录）。手动跑加 --force。
  2. 增量补数据: backend/backtest/data/{SYM}_2026_{15m,30m,1H}.json
     （BTC/ETH 为 _2025_2026）从本地最后一根 K 线起从 OKX 增量拉取并合并写回。
     需要 OKX 代理, 默认 http://127.0.0.1:10808, 可用环境变量 OKX_PROXY 覆盖。
  3. 逐票运行根目录寻优脚本（SKHYNIX 用 skhynix_pattern_opt_local.py,
     skhynix_pattern_opt.py 是公共库不能直接跑）, 日志存 params/run_logs/。
  4. 解析各脚本"汇总推荐"输出, 写入 backend/backtest/params/params_{YYYYMMDD}.md/.json,
     并覆盖 params_latest.md/.json（稳定路径）。
  5. 对比 43 服务器线上配置, 有差异的品种标 ⚠️ 需调整并列出差异字段。
  6. ML 平台双月复验（backend/backtest/ml_platform/run_revalidation.py）:
     重跑已裁决实验 #1-#8 同口径套件, 盯基线漂移与 wf_fail→wf_pass 晋级信号。
     ⚠️ 标记行需人工评审; --skip-reval 跳过, --reval-fast 只跑树模型四项。

用法:
  py scheduledOpt/auto_reopt.py                 # 由计划任务调用, 非执行日自动退出
  py scheduledOpt/auto_reopt.py --force         # 手动立即执行（忽略日期闸门）
  py scheduledOpt/auto_reopt.py --skip-fetch    # 跳过 OKX 补数据
  py scheduledOpt/auto_reopt.py --no-43         # 跳过线上对比
  py scheduledOpt/auto_reopt.py --selftest      # 用根目录已有 *_opt_run.log 测试解析与报告, 不跑寻优
"""
import os
import sys
import json
import re
import time
import argparse
import subprocess
import datetime as dt
import urllib.request

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
PARAMS_DIR = os.path.join(ROOT, "backend", "backtest", "params")
RUNLOG_DIR = os.path.join(PARAMS_DIR, "run_logs")
DATA_DIR = os.path.join(ROOT, "backend", "backtest", "data")
HOST43 = os.environ.get("HOST43", "http://43.108.10.84:5174")
OKX_PROXY = os.environ.get("OKX_PROXY", "http://127.0.0.1:10808")
RUN_MONTHS = (1, 3, 5, 7, 9, 11)

SYMS = ["SNDK", "INTC", "GOOGL", "NVDA", "SKHYNIX", "BTC", "ETH",
        "MU", "AMD", "CL", "TSLA", "AVGO", "SPCX"]

# 根目录寻优脚本（skhynix_pattern_opt.py 是公共库, 不能直接运行）
SCRIPTS = {
    "SNDK": "sndk_pattern_opt.py",
    "INTC": "intc_pattern_opt.py",
    "GOOGL": "googl_pattern_opt.py",
    "NVDA": "nvda_pattern_opt.py",
    "SKHYNIX": "skhynix_pattern_opt_local.py",
    "BTC": "btc_pattern_opt.py",
    "ETH": "eth_pattern_opt.py",
    "MU": "mu_pattern_opt.py",
    "AMD": "amd_pattern_opt.py",
    "CL": "cl_pattern_opt.py",
    "TSLA": "tsla_pattern_opt.py",
    "AVGO": "avgo_pattern_opt.py",
    "SPCX": "spcx_pattern_opt.py",
}

# --selftest 用: 各票已有日志文件名（None=无日志, 跳过）
SELFTEST_LOGS = {
    "SNDK": None, "INTC": "intc_opt_local_run.log", "GOOGL": "googl_opt_run.log",
    "NVDA": "nvda_opt_run.log", "SKHYNIX": "skhynix_opt_local_run.log",
    "BTC": "btc_opt_run.log", "ETH": "eth_opt_run.log", "MU": "mu_opt_run.log",
    "AMD": "amd_opt_run.log", "CL": "cl_opt_run.log", "TSLA": "tsla_opt_run.log",
    "AVGO": "avgo_opt_run.log", "SPCX": "spcx_opt_run.log",
}

# 长样本验证过、不能只看本次结果就切换的品种备注
SPECIAL_NOTES = {
    "BTC": "1h 线上配置（ST 11×6, gate 1440×0.90, TP1 2% 平 30%, 无 ST 跟踪）经 2020-2026 六年长样本验证保留（2026-11-30）；本次 15×6 档仅为近段 regime 占优（长样本全面落后），切换前必须先做长样本复验。",
    "ETH": "1h 线上配置（ST 12×4 无闸门, TP1 1.5% 平 20%, sl=pct 10%）经 6 年长样本验证保留（2026-11-30, 全样本 +256.2%）；本次 15×5 档在长样本退化严重, 不建议切换。",
    "SKHYNIX": "线上 enabled=False, 参数与 1h 推荐一致, 开启即用。",
}


# ── 基础工具 ──────────────────────────────────────────────
class Log:
    def __init__(self, path=None):
        self.f = open(path, "a", encoding="utf-8") if path else None

    def __call__(self, msg=""):
        print(msg)
        if self.f:
            self.f.write(msg + "\n")
            self.f.flush()

    def close(self):
        if self.f:
            self.f.close()


def is_run_day(d):
    """单数月最后一天（1/3/5/7/9/11 月末）。"""
    nxt = d + dt.timedelta(days=1)
    return nxt.month != d.month and d.month in RUN_MONTHS


def http_get_json(url, opener=None, timeout=25):
    op = opener or urllib.request.build_opener(urllib.request.ProxyHandler({}))
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with op.open(req, timeout=timeout) as r:
        return json.loads(r.read().decode())


# ── OKX 增量补数据 ────────────────────────────────────────
def okx_opener():
    if OKX_PROXY:
        return urllib.request.build_opener(urllib.request.ProxyHandler(
            {"http": OKX_PROXY, "https": OKX_PROXY}))
    return urllib.request.build_opener(urllib.request.ProxyHandler({}))


def okx_get(op, url, retries=5):
    err = None
    for i in range(retries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            return json.loads(op.open(req, timeout=20).read())
        except Exception as e:
            err = e
            time.sleep(1.0 * (i + 1))
    return None


def fetch_after(op, inst, bar, after_ts):
    """拉取 inst/bar 中 ts>after_ts 的已确认 K 线（升序返回）。"""
    out, end, miss = {}, None, 0
    while True:
        url = (f"https://www.okx.com/api/v5/market/history-candles"
               f"?instId={inst}&bar={bar}&limit=100")
        if end:
            url += f"&after={end}"
        d = okx_get(op, url)
        if not d or d.get("code") != "0" or not d.get("data"):
            miss += 1
            if miss >= 3:
                break
            time.sleep(2)
            continue
        miss = 0
        rows = d["data"]          # 降序: [ts,o,h,l,c,vol,...,confirm]
        stop = False
        for r in rows:
            ts = int(r[0])
            if ts <= after_ts:
                stop = True
                continue
            if len(r) > 8 and r[8] != "1":   # 未确认根跳过
                continue
            out[ts] = dict(ts=ts, o=float(r[1]), h=float(r[2]), l=float(r[3]),
                           c=float(r[4]), vol=float(r[5]) if len(r) > 5 else 0.0)
        oldest = min(int(r[0]) for r in rows)
        if stop or oldest <= after_ts or len(rows) < 100:
            break
        end = oldest - 1
        time.sleep(0.05)
    return [out[k] for k in sorted(out)]


def find_data_file(sym, tf):
    tfs = "1H" if tf == "1h" else tf
    for suffix in ("2026", "2025_2026"):
        p = os.path.join(DATA_DIR, f"{sym}_{suffix}_{tfs}.json")
        if os.path.exists(p):
            return p
    return None


def refresh_data(log):
    op = okx_opener()
    for sym in SYMS:
        for tf, bar in (("15m", "15m"), ("30m", "30m"), ("1h", "1H")):
            path = find_data_file(sym, tf)
            if not path:
                log(f"[数据] {sym} {tf}: 本地文件不存在, 跳过")
                continue
            try:
                with open(path, encoding="utf-8") as f:
                    old = json.load(f)
                last_ts = max(int(b["ts"]) for b in old)
                new = fetch_after(op, f"{sym}-USDT-SWAP", bar, last_ts)
                merged = old
                if new:
                    m = {int(b["ts"]): b for b in old}
                    for b in new:
                        m[b["ts"]] = b
                    merged = [m[k] for k in sorted(m)]
                    with open(path, "w", encoding="utf-8") as f:
                        json.dump(merged, f)
                last = dt.datetime.fromtimestamp(
                    max(int(b["ts"]) for b in merged) / 1000, dt.UTC)
                log(f"[数据] {sym} {tf}: 新增 {len(new)} 根, "
                    f"最新 {last:%Y-%m-%d %H:%M} UTC（共 {len(merged)} 根）")
                time.sleep(0.3)
            except Exception as e:
                log(f"[数据] {sym} {tf}: !! 补数据失败 {e!r}")
    log("[数据] 增量补数据完成")


# ── 寻优脚本输出解析 ──────────────────────────────────────
RE_REC = re.compile(
    r">>>\s*\S+\s+(15m|30m|1h)\s+推荐: ST (\d+)x([\d.]+)\s+gate=(\S+)\s+"
    r"TP1 ([\d.]+)%/([\d.]+)%\s+sl=(\S+)\s+([\d.]+)%")
RE_MET = re.compile(
    r"\[(PASS|----)\] 全=\s*([+-]?[\d.]+)% OOS=\s*([+-]?[\d.]+)% "
    r"n=\s*(\d+) PF=([\d.]+) 胜(\d+) dd=\s*([\d.]+)%")
RE_SUM = re.compile(
    r"^\s*(15m|30m|1h): ST (\d+)x([\d.]+)\s+闸门 (\S+)\s+"
    r"TP1 ([\d.]+)%/([\d.]+)%\s+sl=(\S+?)([\d.]+)%\s+"
    r"全样本=([+-]?[\d.]+)% OOS=([+-]?[\d.]+)% PASS=(True|False)", re.M)
RE_COV = re.compile(
    r"=====\s*\S+\s+(15m|30m|1h)\s+(\d+) 根\s+(\d{4}-\d{2}-\d{2}) ~ (\d{4}-\d{2}-\d{2})")


def parse_gate(g):
    if g == "无闸门":
        return None
    w, t = g.split("x")
    return (int(w), float(t))


def parse_log(text):
    cov = {}
    for m in RE_COV.finditer(text):
        cov[m.group(1)] = (int(m.group(2)), m.group(3), m.group(4))
    sums = {m.group(1): m for m in RE_SUM.finditer(text)}
    recs = []
    for m in RE_REC.finditer(text):
        tf = m.group(1)
        rec = dict(tf=tf, st_p=int(m.group(2)), st_m=float(m.group(3)),
                   gate=parse_gate(m.group(4)),
                   tp1_pct=float(m.group(5)), tp1_ratio=float(m.group(6)),
                   sl_mode=m.group(7), sl_pct=float(m.group(8)))
        s = sums.get(tf)
        if s:
            rec["gate"] = parse_gate(s.group(4))
            rec.update(total=float(s.group(9)), oos=float(s.group(10)),
                       ok=s.group(11) == "True")
        # 阶段3 Top5 第一行（=推荐组合的 n/PF/胜数/回撤）
        lm = None
        for it in RE_MET.finditer(text[:m.start()]):
            lm = it
        if lm:
            rec.update(ok=lm.group(1) == "PASS", total=float(lm.group(2)),
                       oos=float(lm.group(3)), n=int(lm.group(4)),
                       pf=float(lm.group(5)), wins=int(lm.group(6)),
                       dd=float(lm.group(7)))
        if tf in cov:
            rec["bars"], rec["d0"], rec["d1"] = cov[tf]
        rec.setdefault("ok", False)
        recs.append(rec)
    return recs


# ── 运行寻优脚本 ──────────────────────────────────────────
def gate_str(g):
    return "无闸门" if g is None else f"{g[0]}×{g[1]:g}"


def run_opt_scripts(log, date_tag):
    os.makedirs(RUNLOG_DIR, exist_ok=True)
    env = dict(os.environ, PYTHONIOENCODING="utf-8")
    results = {}
    for sym in SYMS:
        script = os.path.join(HERE, SCRIPTS[sym])
        if not os.path.exists(script):
            log(f"[寻优] {sym}: !! 脚本缺失 {SCRIPTS[sym]}, 跳过")
            results[sym] = []
            continue
        lp = os.path.join(RUNLOG_DIR, f"{sym.lower()}_{date_tag}.log")
        log(f"[寻优] {sym}: 运行 {SCRIPTS[sym]} ...")
        try:
            with open(lp, "w", encoding="utf-8") as lf:
                subprocess.run([sys.executable, script], cwd=HERE,
                               stdout=lf, stderr=subprocess.STDOUT,
                               timeout=7200, env=env)
            with open(lp, encoding="utf-8") as f:
                text = f.read()
            recs = parse_log(text)
            if not recs:
                log(f"[寻优] {sym}: !! 未解析到推荐结果, 见日志 {lp}")
            for r in recs:
                log(f"[寻优] {sym} {r['tf']}: ST {r['st_p']}×{r['st_m']:g} "
                    f"闸门 {gate_str(r['gate'])} TP1 {r['tp1_pct']:g}%/"
                    f"{r['tp1_ratio']:g}% sl={r['sl_mode']}{r['sl_pct']:g}% "
                    f"全={r.get('total', 0):+.1f}% OOS={r.get('oos', 0):+.1f}% "
                    f"PASS={r.get('ok')}")
            results[sym] = recs
        except Exception as e:
            log(f"[寻优] {sym}: !! 运行失败 {e!r}, 日志 {lp}")
            results[sym] = []
    return results


# ── ML 平台双月复验 ───────────────────────────────────────
REVAL_SCRIPT = os.path.join(ROOT, "backend", "backtest", "ml_platform",
                            "run_revalidation.py")


def run_revalidation(log, fast=False):
    """重跑 ML 平台固定复验套件（实验 #1-#8 同口径），盯基线漂移与晋级信号。

    摘要写 ml_platform/reports/revalidation_latest.json；⚠️ 标记行需要人工评审。
    """
    if not os.path.exists(REVAL_SCRIPT):
        log("[复验] !! 未找到 run_revalidation.py, 跳过")
        return
    fast_args = ["--fast"] if fast else []
    log(f"[复验] 运行 run_revalidation.py {' '.join(fast_args) or '(全套件)'} ...")
    try:
        p = subprocess.run([sys.executable, REVAL_SCRIPT] + fast_args,
                           cwd=ROOT, capture_output=True, text=True,
                           timeout=7200, env=dict(os.environ,
                                                  PYTHONIOENCODING="utf-8"))
        out = (p.stdout or "") + (p.stderr or "")
        for line in out.splitlines():
            if ("⚠️" in line or "晋级" in line or "漂移" in line
                    or "复验摘要" in line or "wf_fail" in line
                    or "wf_pass" in line or "跳过" in line or "无漂移" in line):
                log(f"[复验] {line.strip()}")
        log(f"[复验] 完成 rc={p.returncode}")
    except Exception as e:
        log(f"[复验] !! 运行失败 {e!r}")


# ── 43 线上对比 ───────────────────────────────────────────
def get43(log):
    try:
        d = http_get_json(HOST43 + "/api/pattern/trade/config")
        return {s["symbol"].split("-")[0]: s for s in d.get("symbols", [])}
    except Exception as e:
        log(f"[43] !! 获取线上配置失败 {e!r}, 本次跳过对比")
        return None


def compare_one(rec, e):
    """返回差异字段列表（线上值 → 建议值）。"""
    diffs = []

    def chk(name, want, got):
        try:
            if abs(float(want) - float(got)) < 1e-9:
                return
            diffs.append(f"{name} {got:g}→{want:g}")
            return
        except (TypeError, ValueError):
            pass
        if got != want:
            diffs.append(f"{name} {got}→{want}")

    chk("ST periods", rec["st_p"], e.get("st_periods"))
    chk("ST mult", rec["st_m"], e.get("st_multiplier"))
    chk("TP1%", rec["tp1_pct"], e.get("tp1_pct"))
    chk("TP1平仓%", rec["tp1_ratio"], e.get("tp1_ratio"))
    chk("sl_mode", rec["sl_mode"], e.get("sl_mode"))
    chk("sl_pct", rec["sl_pct"], e.get("sl_pct"))
    want_gate = rec["gate"] is not None
    if bool(e.get("atr_pctile_gate")) != want_gate:
        diffs.append("闸门 开→关" if want_gate else "闸门 关→开")
    elif want_gate:
        chk("闸门窗口", rec["gate"][0], e.get("atr_pctile_window"))
        chk("闸门阈值", rec["gate"][1], e.get("atr_pctile_max"))
    if e.get("range_gate"):
        diffs.append("range_gate 线上仍开启")
    return diffs


def compare_online(results, entries, log):
    """对每票取线上 allow_tfs[0] 周期, 与该周期推荐配置对比。"""
    comp = {}
    if not entries:
        return comp
    for sym, recs in results.items():
        if not recs:
            continue
        e = entries.get(sym)
        by_tf = {r["tf"]: r for r in recs}
        if not e:
            comp[sym] = dict(status="❌ 43 无此品种", online_tf=None, diffs=[])
            continue
        tfs = e.get("allow_tfs") or []
        online_tf = tfs[0] if tfs else None
        rec = by_tf.get(online_tf)
        if rec is None:
            comp[sym] = dict(status=f"⚠️ 线上跑 {online_tf}, 本次该周期无推荐",
                             online_tf=online_tf, diffs=[])
            continue
        diffs = compare_one(rec, e)
        note = "（线上 enabled=False）" if not e.get("enabled") else ""
        if diffs:
            comp[sym] = dict(status="⚠️ 需调整" + note, online_tf=online_tf,
                             diffs=diffs)
        else:
            comp[sym] = dict(status="✅ 一致" + note, online_tf=online_tf, diffs=[])
        log(f"[对比] {sym}: {comp[sym]['status']}"
            + ("；差异: " + "; ".join(diffs) if diffs else ""))
    return comp


# ── 报告输出 ──────────────────────────────────────────────
def rec_row(r):
    return (f"{r['st_p']}×{r['st_m']:g}", gate_str(r["gate"]),
            f"{r['tp1_pct']:g}% 平 {r['tp1_ratio']:g}%",
            "ST 线" if r["sl_mode"] == "st" else f"pct {r['sl_pct']:g}%",
            f"{r.get('total', 0):+.1f}%", f"{r.get('oos', 0):+.1f}%",
            f"{r.get('pf', 0):.2f}", f"{r.get('dd', 0):.1f}%",
            (f"{r['wins'] / r['n'] * 100:.0f}%" if r.get("n") else "-"),
            str(r.get("n", "-")), "✅" if r.get("ok") else "❌")


def write_report(results, comp, log, date_tag, data_last, selftest=False):
    os.makedirs(PARAMS_DIR, exist_ok=True)
    now = dt.datetime.now()
    md_path = os.path.join(PARAMS_DIR, f"params_{date_tag}.md")
    js_path = os.path.join(PARAMS_DIR, f"params_{date_tag}.json")
    lines = []
    w = lines.append
    w(f"# 双月自动寻优报告 {date_tag}")
    w("")
    w(f"- 生成时间: {now:%Y-%m-%d %H:%M}" + ("（--selftest 模式: 未刷新数据/未跑寻优, 解析自根目录旧日志）" if selftest else ""))
    w("- 口径: ST 翻转收盘入场, TP1 平比例 + 保本 + ST 跟踪, 0.1%/笔, IS/OOS=70/30;")
    w("  硬约束 PF_oos>1 & IS>0 & OOS≥8笔 & 全样本≥15笔 & dd≤15%, 达标内最大化全样本收益。")
    if data_last:
        w("- 数据增量补至: " + ", ".join(f"{k} {v}" for k, v in data_last.items()))
    w("- 寻优日志: backend/backtest/params/run_logs/, 流水线日志: auto_reopt_{tag}.log".replace("{tag}", date_tag))
    w("")
    if comp:
        w("## 与 43 线上对比（需调整项标 ⚠️）")
        w("")
        w("| 品种 | 线上周期 | 推荐配置（同周期） | 状态 |")
        w("|------|----------|--------------------|------|")
        for sym, recs in results.items():
            if not recs:
                w(f"| {sym} | - | - | ❌ 运行失败/无结果 |")
                continue
            c = comp.get(sym)
            if not c:
                w(f"| {sym} | - | - | （未对比） |")
                continue
            rec = next((r for r in recs if r["tf"] == c.get("online_tf")), None)
            if rec:
                st, g, tp, sl = rec_row(rec)[:4]
                cfg = f"ST {st}, 闸门 {g}, TP1 {tp}, 止损 {sl}"
            else:
                cfg = "-"
            w(f"| {sym} | {c.get('online_tf') or '-'} | {cfg} | {c['status']}"
              + (f"：{'；'.join(c['diffs'])}" if c["diffs"] else "") + " |")
        w("")
    for sym, recs in results.items():
        w(f"## {sym}")
        w("")
        if not recs:
            w("- ❌ 本次运行失败或未解析到结果, 见 run_logs/。")
            w("")
            continue
        w("| 周期 | ST 参数 | ATR 波动高潮闸门 | TP1 | 止损 | 全样本 | OOS | PF | 回撤 | 胜率 | 笔数 | PASS |")
        w("|------|---------|------------------|-----|------|--------|-----|-----|------|------|------|------|")
        for r in recs:
            st, g, tp, sl, tot, oos, pf, dd, wr, n, ok = rec_row(r)
            w(f"| {r['tf']} | {st} | {g} | {tp} | {sl} | {tot} | {oos} | {pf} | {dd} | {wr} | {n} | {ok} |")
        covs = [f"{r['tf']} {r.get('bars', '?')} 根（{r.get('d0', '?')} ~ {r.get('d1', '?')}）"
                for r in recs if r.get("bars")]
        if covs:
            w("")
            w("- 数据覆盖: " + "; ".join(covs))
        note = SPECIAL_NOTES.get(sym)
        if note:
            w("")
            w(f"- 备注: {note}")
        c = comp.get(sym)
        if c and c["diffs"]:
            w("")
            w(f"- ⚠️ 与 43 线上（{c['online_tf']}）差异: {'; '.join(c['diffs'])} —— 同步脚本需人工确认后执行。")
        w("")
    with open(md_path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    # JSON
    js = dict(generated=now.isoformat(timespec="seconds"), selftest=selftest,
              data_last=data_last, symbols={})
    for sym, recs in results.items():
        js["symbols"][sym] = [dict(tf=r["tf"], st_periods=r["st_p"],
                                   st_multiplier=r["st_m"],
                                   gate_window=r["gate"][0] if r["gate"] else None,
                                   gate_max=r["gate"][1] if r["gate"] else None,
                                   tp1_pct=r["tp1_pct"], tp1_ratio=r["tp1_ratio"],
                                   sl_mode=r["sl_mode"], sl_pct=r["sl_pct"],
                                   move_sl_to_entry=True, trail_with_st=True,
                                   total_pct=r.get("total"), oos_pct=r.get("oos"),
                                   pf=r.get("pf"), dd_pct=r.get("dd"),
                                   n=r.get("n"), win_rate=(r["wins"] / r["n"] if r.get("n") else None),
                                   **{"pass": r.get("ok")}) for r in recs]
    if comp:
        js["compare_43"] = {k: dict(status=v["status"], online_tf=v["online_tf"],
                                    diffs=v["diffs"]) for k, v in comp.items()}
    with open(js_path, "w", encoding="utf-8") as f:
        json.dump(js, f, ensure_ascii=False, indent=1)
    # 稳定路径副本
    for src, dst in ((md_path, "params_latest.md"), (js_path, "params_latest.json")):
        with open(os.path.join(PARAMS_DIR, dst), "w", encoding="utf-8") as fo:
            fo.write(open(src, encoding="utf-8").read())
    log(f"[报告] 已写入 {md_path} / {js_path} 及 params_latest.*")


# ── 主流程 ────────────────────────────────────────────────
def collect_data_last(results):
    out = {}
    for sym, recs in results.items():
        for r in recs:
            if r.get("d1"):
                cur = out.get(sym)
                if cur is None or r["d1"] > cur:
                    out[sym] = r["d1"]
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--force", action="store_true", help="忽略日期闸门立即执行")
    ap.add_argument("--skip-fetch", action="store_true", help="跳过 OKX 补数据")
    ap.add_argument("--no-43", action="store_true", help="跳过 43 线上对比")
    ap.add_argument("--selftest", action="store_true",
                    help="解析根目录旧日志测试流程, 不刷数据不跑寻优")
    ap.add_argument("--skip-reval", action="store_true",
                    help="跳过 ML 平台双月复验套件")
    ap.add_argument("--reval-fast", action="store_true",
                    help="复验只跑树模型四项, 跳过 HMM 两项")
    args = ap.parse_args()

    today = dt.date.today()
    date_tag = f"{today:%Y%m%d}"
    os.makedirs(PARAMS_DIR, exist_ok=True)

    if not args.force and not args.selftest and not is_run_day(today):
        chk = os.path.join(PARAMS_DIR, "auto_reopt_last_check.txt")
        with open(chk, "w", encoding="utf-8") as f:
            f.write(f"{today} 非执行日（仅 1/3/5/7/9/11 月最后一天执行）\n")
        print(f"{today} 非执行日, 跳过")
        return

    log = Log(os.path.join(PARAMS_DIR, f"auto_reopt_{date_tag}.log"))
    log(f"===== auto_reopt {today} 开始"
        + ("（--force）" if args.force else "")
        + ("（--selftest）" if args.selftest else "") + " =====")

    try:
        if args.selftest:
            results, data_last = {}, {}
            for sym, lf in SELFTEST_LOGS.items():
                if not lf:
                    results[sym] = []
                    continue
                p = os.path.join(HERE, lf)
                results[sym] = parse_log(open(p, encoding="utf-8").read()) if os.path.exists(p) else []
        else:
            if args.skip_fetch:
                log("[数据] --skip-fetch, 跳过 OKX 补数据")
            else:
                refresh_data(log)
            results = run_opt_scripts(log, date_tag)
            data_last = collect_data_last(results)

        entries = None if args.no_43 else get43(log)
        comp = compare_online(results, entries, log)
        write_report(results, comp, log, date_tag, data_last, selftest=args.selftest)
        if not args.selftest and not args.skip_reval:
            run_revalidation(log, fast=args.reval_fast)
        log("===== auto_reopt 完成 =====")
    finally:
        log.close()


if __name__ == "__main__":
    main()
