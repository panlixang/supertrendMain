"""Hourly regime study. Features end at the signal close, labels start after it."""
import http.client
import json
import os
import urllib.request
from threading import Lock
import math
import time
from functools import lru_cache
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, HTTPException

import backtest_engine
from indicators import super_trend, ta_adx, ta_ema, ta_rma, ta_tr
from position import ExitRules
from research_frames import aggregate, align, lifecycle, validate
from research_entries import entry_comparison
from research_grid import grid_study
from research_structures import structure_study
from research_exits import FEE, analyze_paths

router = APIRouter()
HOUR = 3_600_000
WARMUP = 120
FILES = {"BTC": "BTC_2020_2026_1H.json", "ETH": "ETH_2025_2026_1H.json"}
STATES = ("tight", "wide", "start", "run", "fade", "shock")
ST = {"periods": 10, "multiplier": 3}


QUARTER = HOUR // 4
_recent = {}
_locks = {symbol: Lock() for symbol in FILES}


def okx_page(symbol, after, step):
    interval = "15m" if step == QUARTER else "1H"
    endpoint = "history-candles" if after else "candles"
    query = f"instId={symbol}-USDT-SWAP&bar={interval}&limit={100 if after else 300}"
    if after:
        query += f"&after={after}"
    proxy = os.getenv("OKX_PROXY", "http://127.0.0.1:10808")
    routes = [("www.okx.com", proxy)] if proxy else []
    routes.extend([("www.okx.com", None), ("aws.okx.com", None)])
    for host, route in routes:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({"https": route} if route else {}))
        url = f"https://{host}/api/v5/market/{endpoint}?{query}"
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with opener.open(req, timeout=4) as response:
                payload = json.load(response)
            if payload.get("code") == "0" and payload.get("data"):
                return payload["data"]
        except (OSError, ValueError, http.client.HTTPException):
            continue
    raise ValueError("OKX 行情接口暂不可用")


def recent_bars(symbol, archive_end, step=HOUR):
    # Serialize concurrent refreshes and publish only fully joined snapshots.
    with _locks[symbol]:
        now = int(time.time() * 1000)
        hour = now // step * step
        key = (symbol, step, archive_end)
        saved, previous, pending = _recent.get(key, (0, [], None))
        if saved >= hour and now - saved < 30000:
            return previous, pending, ""
        merged = {b["ts"]: b for b in previous if b["ts"] >= archive_end}
        target = max(merged, default=archive_end)
        after = None
        current = None
        try:
            while True:
                page = okx_page(symbol, after, step)
                oldest = min(int(item[0]) for item in page)
                if after and oldest >= after:
                    raise ValueError("OKX 分页未前进")
                for item in page:
                    ts = int(item[0])
                    if ts < archive_end or ts > hour:
                        continue
                    bar = dict(ts=ts, o=float(item[1]), h=float(item[2]), l=float(item[3]),
                               c=float(item[4]), vol=float(item[5]))
                    if not valid_bar(bar) or ts % step:
                        raise ValueError("OKX 行情异常")
                    if ts == hour:
                        current = bar
                    elif str(item[8]) == "1":
                        merged[ts] = bar
                if oldest <= target + step:
                    break
                after = oldest
                time.sleep(.12)
            if not merged or max(merged) < hour - step:
                raise ValueError("OKX 最新收盘数据尚未就绪")
            if any(ts not in merged for ts in range(archive_end + step, hour, step)):
                raise ValueError("OKX 补齐后仍存在缺口")
            closed = [merged[ts] for ts in sorted(merged)]
            _recent[key] = (now, closed, current)
            return closed, current, ""
        except (ValueError, TypeError, IndexError, KeyError, AttributeError) as error:
            reason = str(error) if str(error).startswith("OKX") else "OKX 数据格式异常"
            return previous, None, reason + "，显示上次可用的已收盘数据"


def valid_bar(bar):
    return (0 < bar["l"] <= min(bar["o"], bar["c"]) <= max(bar["o"], bar["c"]) <= bar["h"]
            and all(math.isfinite(bar[k]) for k in ("o", "h", "l", "c", "vol"))
            and bar["vol"] >= 0)


def load_bars(symbol, source):
    if source == "archive":
        path = Path(__file__).parent / "backtest" / "data" / FILES[symbol]
        if not path.is_file():
            raise HTTPException(404, "服务器缺少该品种的历史文件，请切换至本地缓存。")
        bars = json.loads(path.read_text(encoding="utf-8"))
    else:
        import candle_store
        candles = candle_store.load_candles(f"{symbol}-USDT", "1h", 65000)
        bars = [vars(candle) for candle in candles if candle.confirm]
    cutoff = int(time.time() * 1000) - HOUR
    bars = [b for b in bars if b["ts"] <= cutoff]
    if len(bars) < WARMUP + 73:
        raise HTTPException(422, "至少需要 193 根已收盘的 1h K 线，请切换数据源。")
    for i, bar in enumerate(bars):
        if i and bar["ts"] - bars[i-1]["ts"] != HOUR:
            raise HTTPException(422, "K 线存在缺口或重复时间，请切换数据源。")
        if not valid_bar(bar):
            raise HTTPException(422, "K 线价格异常。")
    return bars


def classify(er, old_er, chop, ratio, overlap, breakout):
    if ratio >= 1.8:
        return "shock"
    if breakout and er >= .25 and er > old_er and ratio >= 1:
        return "start"
    if old_er >= .35 and er < old_er - .15:
        return "fade"
    if er >= .35 and chop < 50 and overlap < .65:
        return "run"
    return "tight" if ratio < .9 else "wide"


def features(bars, begin=WARMUP):
    o, h, l, c = [[b[k] for b in bars] for k in "ohlc"]
    st = super_trend(o, h, l, c, **ST)
    tr = ta_tr(h, l, c)
    fast, slow = ta_rma(tr, 14), ta_rma(tr, 100)
    adx = ta_adx(h, l, c, 14)
    ema = ta_ema(c, 24)
    path = [0.]
    for a, b in zip(c, c[1:]):
        path.append(path[-1] + abs(b-a))

    def efficiency(i, n):
        distance = path[i] - path[i-n]
        return abs(c[i] - c[i-n]) / distance if distance else 0.

    rows = []
    last_flip = max((f["i"] for f in st["flips"] if f["i"] < begin - 6), default=None)
    # Precompute the six-hour reference inside the warm-up, before the sample boundary.
    for i in range(begin - 6, len(bars)):
        top, bottom = max(h[i-24:i]), min(l[i-24:i])
        width = top - bottom
        high, low = max(h[i-23:i+1]), min(l[i-23:i+1])
        prev_high, prev_low = max(h[i-47:i-23]), min(l[i-47:i-23])
        union = max(high, prev_high) - min(low, prev_low)
        overlap = max(0, min(high, prev_high) - max(low, prev_low)) / union if union else 1.
        chop = 100 * math.log(max(1, sum(tr[i-23:i+1]) / (high-low)), 24) if high > low else 100.
        ratio = fast[i] / slow[i] if slow[i] else 0.
        er, old_er = efficiency(i, 24), efficiency(i-6, 24)
        breakout = 1 if c[i] > top else -1 if c[i] < bottom else 0
        state = classify(er, old_er, chop, ratio, overlap, breakout)
        side = st["trend"][i]
        flip = side if side != st["trend"][i-1] else 0
        if flip:
            last_flip = i
        prior_flips = sum(st["trend"][j] != st["trend"][j-1]
                          for j in range(i-24, i)) if flip else None
        age = i - last_flip if last_flip is not None else None
        line = st["up"][i] if side > 0 else st["dn"][i]
        distance = (c[i]-bottom if side > 0 else top-c[i])
        extension = distance / fast[i] if fast[i] else 0.
        extreme, series = (bottom, l) if side > 0 else (top, h)
        leg_hours = next(n for n in range(1, 25) if series[i-n] == extreme)
        ema_gap = side * (c[i] - ema[i]) / fast[i] if fast[i] else None
        adx_delta = adx[i] - adx[i-6]
        if er < old_er and adx_delta < 0:
            momentum = "weakening"
        elif er > old_er and adx_delta > 0:
            momentum = "strengthening"
        else:
            momentum = "mixed"
        bucket = "near" if extension < 3 else "mid" if extension < 4 else "far"
        transition = None
        if len(rows) >= 6 and rows[-6]["state"] in ("tight", "wide"):
            transition = "inside" if not breakout else "up" if breakout > 0 else "down"
        rows.append(dict(atr14=fast[i], distance=bucket, transition=transition, ts=bars[i]["ts"],
                         state=state, side=side, flip=flip, line=line, age=age, priorFlips=prior_flips,
                         legHours=leg_hours, emaGap=ema_gap, atrPct=fast[i]/c[i]*100,
                         adx=adx[i], adxDelta=adx_delta, momentum=momentum,
                         er=round(er, 3), delta=round(er-old_er, 3), chop=round(chop, 1),
                         ratio=round(ratio, 3), overlap=round(overlap*100, 1), breakout=breakout,
                         location=round((c[i]-bottom)/width*100, 1) if width else None,
                         extension=round(extension, 2)))
    # Mark the first closing break for every frozen range, even before its outcome is known.
    for offset, row in enumerate(rows):
        row.setdefault("boxBreak", 0)
        if row["state"] not in ("tight", "wide") or row["atr14"] <= 0:
            continue
        i = begin - 6 + offset
        hit = first_break(bars, i)
        if hit:
            j, direction, _ = hit
            rows[offset + j - i].setdefault("boxBreak", direction)
    return rows[6:]


def first_break(bars, i):
    box = bars[i-23:i+1]
    top = max(b["h"] for b in box)
    bottom = min(b["l"] for b in box)
    for j in range(i+1, min(i+7, len(bars))):
        if bars[j]["c"] > top:
            return j, 1, top
        if bars[j]["c"] < bottom:
            return j, -1, bottom
    return None


def st_by_close(bars, step):
    if len(bars) < 11:
        return {}
    st = super_trend(*[[b[k] for b in bars] for k in "ohlc"], **ST)
    return {bar["ts"] + step: side for bar, side in zip(bars, st["trend"]) if side}


@lru_cache(maxsize=2)
def quarter_history(path, modified):
    bars = json.loads(path.read_text(encoding="utf-8"))
    if not bars or any(bar["ts"] != bars[0]["ts"] + i*QUARTER or not valid_bar(bar)
                       for i, bar in enumerate(bars)):
        raise ValueError("15m 历史文件不连续")
    return bars


def add_frames(symbol, source, bars, rows):
    quarters = {}
    short_bars = []
    warning = ""
    path = Path(__file__).parent / "backtest" / "data" / FILES[symbol].replace("1H", "15m")
    if source != "cache":
        try:
            archive = quarter_history(path, path.stat().st_mtime_ns)
            # Recompute from the same archive origin across different sample splits.
            short_bars = archive
            if source == "auto" and bars[-1]["ts"] + HOUR > archive[-1]["ts"] + QUARTER:
                recent, _, warning = recent_bars(symbol, archive[-1]["ts"], QUARTER)
                if recent:
                    overlap = int(recent[0]["ts"] == archive[-1]["ts"])
                    short_bars = archive[:len(archive)-overlap] + recent
            end = max(0, (bars[-1]["ts"] + HOUR - archive[0]["ts"]) // QUARTER)
            short_bars = short_bars[:end]
            quarters = st_by_close(short_bars, QUARTER)
        except (OSError, ValueError, KeyError, TypeError):
            warning = "15m 历史不可用"
    else:
        warning = "服务缓存只提供小时线，15m 与综合评分暂缺"
    four = aggregate(bars, 4)
    swing = {r["ts"] + 4*HOUR: r for r in features(four)} if len(four) > WARMUP else {}
    day = st_by_close(aggregate(bars, 24), 24*HOUR)
    align(rows, quarters, swing, day)
    return warning, short_bars


def outcome(bars, i, hours, row):
    future = bars[i+1:i+hours+1]
    price = bars[i]["c"]
    up = (max(b["h"] for b in future)/price-1)*100
    down = (1-min(b["l"] for b in future)/price)*100
    direction = row["side"]
    gain = (future[-1]["c"]/price-1)*100
    path = sum(abs(b["c"]-bars[i+j]["c"]) for j, b in enumerate(future))
    net = future[-1]["c"] - price
    trend = abs(net) / path >= .3 if path else False
    first = "none"
    for b in future:
        hit_up, hit_down = b["h"] >= price*1.02, b["l"] <= price*.98
        if hit_up or hit_down:
            first = "both" if hit_up and hit_down else "up" if hit_up else "down"
            break
    return dict(trend=trend, aligned=trend and net*direction > 0,
                rising=trend and net > 0, falling=trend and net < 0,
                up=max(0, up), down=max(0, down), first=first, gain=gain*direction,
                favorable=max(0, up if direction > 0 else down),
                adverse=max(0, down if direction > 0 else up),
                target=first == ("up" if direction > 0 else "down"))


def summarize(samples, field="state"):
    groups = []
    categories = {"state": STATES, "distance": ("near", "mid", "far"),
                  "transition": ("up", "down", "inside")}[field]
    for state in ("all", *categories):
        group = [v for row, v in samples if state == "all" or row[field] == state]
        count = len(group)
        stats = {k: round(sum(v[k] for v in group)/count, 4) if count else None
                 for k in ("trend", "aligned", "rising", "falling", "up", "down",
                           "gain", "favorable", "adverse", "target")}
        groups.append(dict(state=state, count=count, **stats))
    return groups


def breakout_detail(bars, rows, begin, j, side, boundary, atr, hours, result):
    bar = bars[j]
    close = bar["c"]
    span = bar["h"] - bar["l"]
    body = abs(close - bar["o"]) / span if span else 0.
    tail = bar["h"] - close if side > 0 else close - bar["l"]
    location = 1 - tail / span if span else .5
    volume = sum(b.get("vol", 0) for b in bars[j-20:j]) / 20
    relative = bar.get("vol", 0) / volume if volume > 0 else None
    distance = side * (close - boundary) / atr
    retest = min(side * (b["c"] - boundary) for b in bars[j+1:j+4]) / atr

    # A matching ST already active at the break is distinct from waiting for a flip.
    index = j - begin
    current = rows[index]
    delay = None
    if current["side"] == side:
        delay = -current["age"] if current["age"] is not None else None
        timing = "same" if current["flip"] else "before"
    else:
        for k in range(1, 4):
            if rows[index+k]["flip"] == side:
                delay = k
                break
        timing = "late" if delay else "absent"

    metrics = dict(delay=delay, moved=None, remaining=None, adverse=None, net=None)
    if timing != "absent":
        entry = j + delay if timing == "late" else j
        price = bars[entry]["c"]
        future = bars[entry+1:j+hours+1]
        high = max(b["h"] for b in future)
        low = min(b["l"] for b in future)
        favorable = high - price if side > 0 else price - low
        adverse = price - low if side > 0 else high - price
        metrics.update(moved=side*(price-close)/atr, remaining=max(0, favorable)/atr,
                       adverse=max(0, adverse)/atr, net=side*(future[-1]["c"]-price)/atr)
    # Rebase after the confirmation window so its own move is excluded.
    confirmed = bars[j+3]["c"]
    after = side * (bars[j+hours]["c"] - confirmed) / atr
    return dict(side=side, result=result, volume=relative, body=body, location=location,
                after=after, after_up=after > 0,
                distance=distance, retest=retest, timing=timing, **metrics)


def detail_groups(events):
    def summarize(group):
        count = len(group)
        stats = dict(count=count, continued=sum(e["result"] == "continued" for e in group),
                     failed=sum(e["result"] == "failed" for e in group))
        for field in ("delay", "moved", "remaining", "adverse", "net", "after", "after_up"):
            values = [e[field] for e in group if e[field] is not None]
            stats[field] = round(sum(values)/len(values), 3) if values else None
        return stats

    groups = {"all": summarize(events)}
    for field, threshold in (("volume", 1.5), ("body", .6), ("location", .8), ("distance", .5)):
        valid = [e for e in events if e[field] is not None]
        groups[field] = [summarize([e for e in valid if e[field] >= threshold]),
                         summarize([e for e in valid if e[field] < threshold])]
    groups["retest"] = [summarize([e for e in events if e["retest"] > 0]),
                        summarize([e for e in events if -.5 < e["retest"] <= 0]),
                        summarize([e for e in events if e["retest"] <= -.5])]
    for timing in ("before", "same", "late", "absent"):
        groups[timing] = summarize([e for e in events if e["timing"] == timing])
    return groups


def breakout_study(bars, rows, begin, hours):
    """Freeze the box at the observation close. Never reselect a later breakout."""
    events = []
    unique = {}
    for offset, row in enumerate(rows):
        if row["state"] not in ("tight", "wide") or row["atr14"] <= 0:
            continue
        i = begin + offset
        if i + 6 + hours >= len(bars):
            break
        result = "inside"
        hit = first_break(bars, i)
        if hit:
            j, side, boundary = hit
            close = bars[j]["c"]
            end = bars[j+hours]["c"]
            if (end - boundary) * side <= 0:
                result = "failed"
            elif (end - close) * side >= row["atr14"]:
                result = "continued"
            else:
                result = "weak"
            if j not in unique:
                unique[j] = breakout_detail(bars, rows, begin, j, side, boundary,
                                            row["atr14"], hours, result)
        events.append((row, result))

    # Fixed spacing is chosen before inspecting whether the setup breaks out.
    spaced = []
    next_ts = 0
    for row, result in events:
        if row["ts"] >= next_ts:
            spaced.append((row, result))
            next_ts = row["ts"] + (6 + hours) * HOUR
    details = {name: detail_groups([e for e in unique.values() if not side or e["side"] == side])
               for name, side in (("both", 0), ("up", 1), ("down", -1))}
    return dict(hourly=breakout_groups(events), spaced=breakout_groups(spaced), details=details)


def breakout_groups(events):
    groups = []
    for name, matches in (
        ("all", lambda r: True),
        ("compressed", lambda r: r["ratio"] < .9),
        ("normal", lambda r: r["ratio"] >= .9),
        ("rising", lambda r: r["delta"] > 0),
        ("flat", lambda r: r["delta"] <= 0),
        ("overlap", lambda r: r["overlap"] >= 65),
        ("shift", lambda r: r["overlap"] < 65),
        ("choppy", lambda r: r["chop"] >= 50),
        ("smooth", lambda r: r["chop"] < 50),
    ):
        group = [result for row, result in events if matches(row)]
        breaks = len(group) - group.count("inside")
        groups.append(dict(name=name, count=len(group), breaks=breaks,
                           continued=group.count("continued"), failed=group.count("failed")))
    return groups


def compare(bars, rows, symbol):
    states = {r["ts"]: r["state"] for r in rows}
    flips = {r["ts"]: r["flip"] for r in rows if r["flip"]}
    btc = symbol == "BTC"
    exits = ExitRules(tp1_pct=2 if btc else 1.5, tp1_ratio=30 if btc else 20,
                      sl_mode="pct" if btc else "st", sl_pct=2, trail_with_st=not btc)
    results = []
    baseline = []
    def run(block, rules=exits):
        return backtest_engine.run_backtest(
            bars, ST, exit_rules=rules, fee_rate=FEE, flip_mode="close_only",
            block_if=block, full_trades=True)

    ranges = ("tight", "wide")
    outside = tuple(s for s in STATES if s not in ranges)
    actions = {}
    for name, allowed, rules in (
        ("base", STATES, exits),
        ("trend", ("start", "run"), exits),
        ("outside", outside, exits),
        ("reverse", STATES, None),
        ("filtered", outside, None),
    ):
        test = run(lambda ts: states.get(ts) not in allowed, rules)
        if "error" in test:
            break
        trades = test["trades_list"]
        if name == "base":
            baseline = trades
        reversals = [t for t in trades if t["reason"] == "反向信号"]
        if name == "filtered":
            actions = {ts: "skip" for ts in flips if states[ts] in ranges}
            for trade in trades:
                actions[trade["entry_ts"]] = "open"
            for trade in reversals:
                actions[trade["exit_ts"]] = "close"
        results.append(dict(name=name, count=len(trades), net=test["return_pct"], dd=test["max_dd_pct"],
                            longs=sum(t["side"] == "long" for t in trades),
                            reverse=len(reversals), inRange=sum(states[t["exit_ts"]] in ranges for t in reversals),
                            pending=sum(bool(t.get("open")) for t in trades),
                            stop=sum(t["reason"] == "止损" for t in trades),
                            protected=sum(t["reason"] == "保本止损" for t in trades)))
    paths = analyze_paths(bars, rows, baseline)
    for name, side in (("long", 1), ("short", -1)):
        if baseline and all(t["side"] == name for t in baseline):
            paths[name] = {key: paths[key] for key in ("all", "range", "trend", "other")}
        else:
            test = run(lambda ts: flips.get(ts) != side)
            paths[name] = analyze_paths(bars, rows, test.get("trades_list", []))
    return results, paths, actions


@router.get("/api/market-research")
def study(symbol: Literal["BTC", "ETH"] = "BTC", source: Literal["auto", "archive", "cache"] = "auto", chart_end: int = 0,
          days: int = 365, hours: int = 24, sample: Literal["all", "early", "late"] = "all"):
    if days not in (0, 90, 365, 730) or hours not in (6, 12, 24, 48, 72):
        raise HTTPException(422, "不支持的时间范围")
    bars = load_bars(symbol, "archive" if source == "auto" else source)
    current = None
    warning = ""
    okx_start = None
    if source == "auto":
        recent, current, warning = recent_bars(symbol, bars[-1]["ts"])
        if recent:
            okx_start = recent[0]["ts"]
            if bars[-1]["ts"] == okx_start:
                bars.pop()
            bars.extend(recent)
    begin = max(WARMUP, len(bars)-days*24) if days else WARMUP
    split = begin + int((len(bars)-begin)*.7)
    if sample == "late":
        begin = split
    elif sample == "early":
        bars = bars[:split]
    rows = features(bars, begin)
    if len(rows) <= hours:
        raise HTTPException(422, "样本不足，请扩大研究范围或缩短验证窗口。")
    frame_warning, quarters = add_frames(symbol, source, bars, rows)
    samples = [(r, outcome(bars, i, hours, r)) for i, r in enumerate(rows, begin)
               if i + hours < len(bars)]
    flips = [(r, v) for r, v in samples if r["flip"]]
    labels = {r["ts"]: v for r, v in samples}
    chart = []
    stop = len(bars)
    if chart_end:
        stop = min(stop, max(begin + 1, (chart_end - bars[0]["ts"]) // HOUR + 1))
    for i in range(max(begin, stop - 2160), stop):
        row = rows[i-begin]
        chart.append({**row, **{k: bars[i][k] for k in "ohlc"}, "outcome": labels.get(row["ts"])})
    if stop != len(bars) or sample == "early":
        current = None
    tests, paths, actions = compare(bars, rows, symbol)
    for item in chart:
        item["reverseAction"] = actions.get(item["ts"])
    return dict(start=rows[0]["ts"], end=rows[-1]["ts"], count=len(rows), chart=chart,
                current=current, warning=warning, okx_start=okx_start,
                frames=validate(rows, samples, hours), frameWarning=frame_warning,
                structures=structure_study(bars, rows, quarters),
                lifecycle=lifecycle(flips), grid=grid_study(bars, rows),
                all=summarize(samples), flips=summarize(flips), distances=summarize(flips, "distance"),
                transitions=summarize([(r, v) for r, v in samples if r["transition"]], "transition"),
                setups=breakout_study(bars, rows, begin, hours),
                tests=tests, paths=paths, entries=entry_comparison(bars, rows, ST))

