"""Paired exit experiments on the research engine's close_only entries."""
from statistics import mean, median

FEE = .0005
HORIZONS = (1, 3, 6, 12, 24)
REGIMES = {"range": ("tight", "wide"), "trend": ("start", "run"),
           "other": ("fade", "shock")}


# Drawdown from the favorable extreme, in entry ATR14 units.
TRAIL_WIDTH = {"tight": .75, "wide": 1., "start": 2., "run": 2., "fade": .5, "shock": .5}


def trade_path(bars, start, row, trade, by_time):
    price = trade["entry"]
    side = 1 if trade["side"] == "long" else -1
    atr = row["atr14"]
    duration = trade["bars"]
    fills = trade["exits"]
    quantity = sum(fill["qty"] for fill in fills)
    remaining = 1.
    realized = -FEE
    peak = peak_net = peak_hour = 0
    # Returns are fractions of initial equity, including the engine's entry fee.
    marks = [-FEE]
    alternatives = {}
    checkpoints = {}
    trigger = None
    previous_state = row["state"]
    for hour in range(1, duration + 1):
        bar = bars[start + hour]
        stopped = hour == duration and trade["reason"] != "反向信号"
        favorable = bar["h"] if side > 0 else bar["l"]
        if stopped:
            # The engine processes the stop before any favorable extreme on this bar.
            favorable = fills[-1]["px"]
        for fill in fills:
            if fill["ts"] != bar["ts"]:
                continue
            weight = fill["qty"] / quantity
            realized += (1-FEE) * weight * (side*(fill["px"]-price) - FEE*fill["px"]) / price
            remaining = max(0., remaining - weight)
        excursion = side * (favorable-price) / atr
        if excursion > peak:
            peak, peak_hour = excursion, hour
        scale = (1-FEE) * remaining / price
        peak_net = max(peak_net, realized + scale*(side*(favorable-price) - FEE*favorable))
        mark = realized + scale*side*(bar["c"]-price)
        liquidation = mark - scale*FEE*bar["c"]
        marks.append(mark)
        close_atr = side*(bar["c"]-price)/atr
        if remaining > 1e-9 and hour < duration:
            if hour in (6, 12) and peak < 1:
                alternatives[f"time{hour}"] = (hour, liquidation)
            current = by_time[bar["ts"]]
            state = current["state"]
            if current["momentum"] == "weakening":
                alternatives.setdefault("decay", (hour, liquidation))
                if peak >= 2:
                    alternatives.setdefault("decay2", (hour, liquidation))
            if peak >= 2:
                if close_atr <= peak - TRAIL_WIDTH[row["state"]]:
                    alternatives.setdefault("frozen", (hour, liquidation))
                if trigger is None and close_atr <= peak - TRAIL_WIDTH[state]:
                    trigger = (previous_state, state)
                    alternatives["dynamic"] = (hour, liquidation)
                if close_atr <= peak - 1:
                    alternatives.setdefault("trail", (hour, liquidation))
                if close_atr <= 0:
                    alternatives.setdefault("flat", (hour, liquidation))
            previous_state = state
        if hour in HORIZONS:
            checkpoints[hour] = liquidation

    for hour in HORIZONS:
        if hour >= duration:
            checkpoints[hour] = realized
    return dict(side=side, state=row["state"], peak=peak, peak_hour=peak_hour, duration=duration,
                net=realized, giveback=max(0., peak_net-realized), checkpoints=checkpoints,
                marks=marks, alternatives=alternatives, trigger=trigger)


def replay(paths, rule):
    equity = peak = 1.
    drawdown = 0.
    changed = wins = 0
    returns = []
    for path in paths:
        alternative = path["alternatives"].get(rule)
        end, result = alternative or (path["duration"], path["net"])
        changed += int(alternative is not None)
        wins += int(result > 0)
        returns.append(result)
        for mark in path["marks"][:end] + [result]:
            value = equity * (1 + mark)
            peak = max(peak, value)
            drawdown = max(drawdown, 1 - value/peak)
        equity *= 1 + result
    return dict(rule=rule, changed=changed, wins=wins, average=100*mean(returns),
                net=100*(equity-1), dd=100*drawdown)


def dynamic_effect(paths):
    # Pair by entry, including trades where only the frozen rule exited early.
    groups = {}
    for path in paths:
        original = (path["duration"], path["net"])
        frozen = path["alternatives"].get("frozen", original)
        dynamic = path["alternatives"].get("dynamic", original)
        if dynamic[0] == frozen[0]:
            continue
        key = "earlier" if dynamic[0] < frozen[0] else "later"
        groups.setdefault(key, []).append((dynamic[0] - frozen[0], dynamic[1] - frozen[1]))
    return [dict(timing=key, count=len(pairs), hours=mean(h for h, _ in pairs),
                 better=sum(diff > 0 for _, diff in pairs),
                 delta=100*mean(diff for _, diff in pairs)) for key, pairs in groups.items()]


def trigger_stats(paths):
    groups = {}
    for path in paths:
        if path["trigger"] is None:
            continue
        previous, current = path["trigger"]
        hour, net = path["alternatives"]["dynamic"]
        groups.setdefault(current, []).append((previous != current, hour, net - path["net"]))
    return [dict(state=state, count=len(items), switched=sum(x[0] for x in items),
                 hours=median(x[1] for x in items), better=sum(x[2] > 0 for x in items),
                 delta=100*mean(x[2] for x in items)) for state, items in sorted(groups.items())]


def summarize_paths(paths):
    if not paths:
        return None
    checkpoints = []
    for hour in HORIZONS:
        returns = [p["checkpoints"][hour] for p in paths]
        checkpoints.append(dict(hour=hour, average=100*mean(returns), median=100*median(returns),
                                wins=sum(r > 0 for r in returns),
                                active=sum(p["duration"] > hour for p in paths)))
    levels = []
    for level in (1, 2, 3):
        reached = [p for p in paths if p["peak"] >= level]
        levels.append(dict(level=level, count=len(reached), losses=sum(p["net"] < 0 for p in reached),
                           giveback=100*mean(p["giveback"] for p in reached) if reached else None))
    peak_hours = [p["peak_hour"] for p in paths if p["peak"] > 0]
    return dict(count=len(paths), longs=sum(p["side"] > 0 for p in paths),
                peakHour=median(peak_hours) if peak_hours else None,
                positive=len(peak_hours), checkpoints=checkpoints, levels=levels,
                effects=dynamic_effect(paths), triggers=trigger_stats(paths),
                rules=[replay(paths, rule) for rule in
                       ("base", "time6", "time12", "flat", "trail", "frozen", "dynamic", "decay", "decay2")])


def analyze_paths(bars, rows, trades):
    by_time = {row["ts"]: row for row in rows}
    paths = []
    for trade in trades:
        row = by_time[trade["entry_ts"]]
        if trade.get("open") or row["atr14"] <= 0:
            continue
        index = (trade["entry_ts"] - bars[0]["ts"]) // 3_600_000
        paths.append(trade_path(bars, index, row, trade, by_time))
    result = {"all": summarize_paths(paths)}
    for name, states in REGIMES.items():
        result[name] = summarize_paths([p for p in paths if p["state"] in states])
    return result
