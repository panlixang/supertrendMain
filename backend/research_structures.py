"""Hourly direction experiments, with intrahour fills only for 15m pullbacks."""
from math import prod
from statistics import mean, median

from research_exits import FEE
from research_frames import HOUR

QUARTER = HOUR // 4


def pullback(bars, rows, quarters, index, step):
    signal = rows[index]
    side = signal["flip"]
    start = signal["ts"] + HOUR
    level = bars[index]["c"] - side * .5 * signal["atr14"]
    touched = False
    for j in range(index+1, min(index+7, len(rows))):
        bar = bars[j]
        if step == QUARTER:
            pos = (bar["ts"] - quarters[0]["ts"]) // QUARTER
            parts = quarters[pos:pos+4]
        else:
            parts = [bar]
        for part in parts:
            time = part["ts"] + step
            if time == bar["ts"] + HOUR and rows[j]["flip"]:
                return None
            extreme = part["l"] if side > 0 else part["h"]
            touched = touched or side * (extreme - level) <= 0
            if touched and side * (part["c"] - level) > 0:
                return (j, side, part["c"], start, (time-start)/HOUR)
    return None


def entries(bars, rows, quarters, history, begin):
    plans = {key: [] for key in "ABCDEF"}
    for i, (bar, row) in enumerate(zip(bars, rows)):
        stamp = bar["ts"] + HOUR
        price = bar["c"]
        if row["flip"]:
            plans["A"].append((i, row["flip"], price, stamp, 0))
            for key, step in (("B", HOUR), ("C", QUARTER)):
                order = pullback(bars, rows, quarters, i, step)
                if order:
                    plans[key].append(order)
        previous = history[begin+i-20:begin+i]
        if row["side"] == 1 and price > max(b["h"] for b in previous):
            plans["D"].append((i, 1, price, stamp, 0))
        elif row["side"] == -1 and price < min(b["l"] for b in previous):
            plans["D"].append((i, -1, price, stamp, 0))
        if row["boxBreak"] == row["side"]:
            plans["E"].append((i, row["boxBreak"], price, stamp, 0))
        swing = row["mtf"]["swing"]
        if swing and row["emaGap"] is not None:
            ema = price - row["side"] * row["emaGap"] * row["atr14"]
            extreme = bar["l"] if swing > 0 else bar["h"]
            if swing*(price-ema) > 0 and swing*(extreme-ema) <= 0:
                plans["F"].append((i, swing, price, stamp, 0))
    return plans


def simulate(bars, rows, orders, key, direction):
    signals = {order[0]: order for order in orders if not direction or order[1] == direction}
    equity = peak = 1.
    drawdown = 0.
    active = None
    closed = {}
    longs = shorts = 0
    for i, (bar, row) in enumerate(zip(bars, rows)):
        close = bar["c"]
        order = signals.get(i)
        # A quarter-hour confirmation can precede an opposite flip at this hour's close.
        if key == "C" and order and not active:
            _, side, entry, stamp, _ = order
            active = (side, entry, stamp, None)
            longs += int(side > 0)
            shorts += int(side < 0)
            order = None
        if active:
            side, entry, stamp, stop = active
            exit_price = None
            if stop is None:
                if row["flip"] == -side:
                    exit_price = close
            else:
                adverse = bar["l"] if side > 0 else bar["h"]
                if side*(adverse-stop) <= 0:
                    exit_price = min(stop, bar["o"]) if side > 0 else max(stop, bar["o"])
                elif key == "E":
                    if row["side"] != side:
                        exit_price = close
                    else:
                        active = (side, entry, stamp, row["line"])
                else:
                    extreme = bar["h"] if side > 0 else bar["l"]
                    candidate = extreme - side*3*row["atr14"]
                    if side*(candidate-stop) > 0:
                        active = (side, entry, stamp, candidate)
            if exit_price is not None:
                ratio = exit_price / entry
                net = (1-FEE)*(1 + side*(ratio-1) - FEE*ratio) - 1
                closed[stamp] = net
                equity *= 1 + net
                active = None

        if not active and order:
            _, side, entry, stamp, _ = order
            stop = None
            if key == "E":
                stop = row["line"]
            elif key == "F":
                stop = entry - side*3*row["atr14"]
            active = (side, entry, stamp, stop)
            longs += int(side > 0)
            shorts += int(side < 0)
        value = equity
        if active:
            side, entry, _, _ = active
            value *= (1-FEE)*(1 + side*(close/entry-1))
        peak = max(peak, value)
        drawdown = max(drawdown, 1-value/peak)
    returns = list(closed.values())
    return dict(key=key, longs=longs, shorts=shorts, closed=len(closed),
                win=mean(x > 0 for x in returns) if returns else None,
                net=(value-1)*100, dd=drawdown*100), closed


def compound(returns):
    return 100*(prod(1+x for x in returns)-1) if returns else None


def tranche_return(side, entry, close, exiting):
    ratio = close / entry
    return (1-FEE)*(1 + side*(ratio-1) - (FEE*ratio if exiting else 0)) - 1


def split_study(bars, rows, plans, direction, filtered):
    """Size both tranches from equity at the flip. Unfilled cash earns zero."""
    weights = (1., .7, .5, .3, .2, 0.)
    stats = [dict(base=w, closed=0, wins=0, filled=0, equity=1., peak=1., dd=0.)
             for w in weights]
    reserve = {o[3]: o for o in plans["C"]}
    active = None
    for i, (bar, row) in enumerate(zip(bars, rows)):
        close = bar["c"]
        flip = row["flip"]
        first = second = 0.
        if active:
            side, entry, order = active
            filled = order is not None and i >= order[0]
            first = tranche_return(side, entry, close, bool(flip))
            if filled:
                second = tranche_return(side, order[2], close, bool(flip))
            if flip:
                for s in stats:
                    w = s["base"]
                    if not w and not filled:
                        continue
                    net = w*first + (1-w)*second
                    s["equity"] *= 1 + net
                    s["closed"] += 1
                    s["wins"] += int(net > 0)
                    s["filled"] += int(filled and w < 1)
                active = None
                first = second = 0.
        if flip and (not direction or direction == flip):
            if not (filtered and row["legHours"] > 12 and row["distance"] == "far"):
                active = (flip, close, reserve.get(bar["ts"] + HOUR))
                first = -FEE
        # One mark per hourly close, after any reversal and new opening fee.
        for s in stats:
            w = s["base"]
            value = s["equity"] * (1 + w*first + (1-w)*second)
            s["peak"] = max(s["peak"], value)
            s["dd"] = max(s["dd"], 100*(1-value/s["peak"]))
            s["net"] = 100*(value-1)
    return [dict(base=s["base"], closed=s["closed"], filled=s["filled"],
                 win=s["wins"]/s["closed"] if s["closed"] else None,
                 net=s["net"], dd=s["dd"]) for s in stats]


def environment_test(rows, direct, waiting):
    """Fixed hypothesis: immediate if aligned, wait otherwise. Closed pairs only."""
    from math import log1p
    from random import Random

    start = rows[0]["ts"]
    span = rows[-1]["ts"] + HOUR - start
    cut = start + ((len(rows)*2 + 4)//5)*HOUR
    weights = (1., .7, .5, .3, .2, 0.)
    train = []
    folds = [[], [], []]
    flips = [r for r in rows if r["flip"]]
    for row, exit_row in zip(flips, flips[1:]):
        stamp = row["ts"] + HOUR
        a, c = direct[stamp], waiting.get(stamp, 0.)
        if min(a, c) <= -1:
            return None
        if row["ts"] < cut:
            # Only use results known before the first validation signal.
            if exit_row["ts"] < cut:
                train.append((a, c))
            continue
        index = (row["ts"] - start) * 5 // span - 2
        aligned = row["mtf"]["swing"] == row["flip"]
        folds[index].append((row["ts"], aligned, a, c))
    if not train or not all(folds):
        return None
    weight = max(weights, key=lambda w: sum(log1p(w*a+(1-w)*c) for a, c in train))
    blocks = [[0., 0] for _ in range((start+span-1-cut)//(28*24*HOUR)+1)]
    gaps = {True: [], False: []}

    def evaluate(pairs):
        base, dynamic = [], []
        for ts, aligned, a, c in pairs:
            b = weight*a + (1-weight)*c
            d = a if aligned else c
            base.append(b)
            dynamic.append(d)
            gaps[aligned].append(a-c)
            block = blocks[(ts-cut)//(28*24*HOUR)]
            block[0] += log1p(d)-log1p(b)
            block[1] += 1
        return dict(count=len(pairs), base=compound(base), dynamic=compound(dynamic),
                    direct=compound([p[2] for p in pairs]), wait=compound([p[3] for p in pairs]))

    periods = [evaluate(f) for f in folds]
    if not all(gaps.values()):
        return None
    # Resample time blocks together for both policies to retain local clustering.
    rng = Random(314159)
    interval = None
    if sum(n > 0 for _, n in blocks) >= 10:
        draws = []
        for _ in range(2000):
            sample = rng.choices(blocks, k=len(blocks))
            n = sum(x[1] for x in sample)
            if n:
                draws.append(10000*sum(x[0] for x in sample)/n)
        draws.sort()
        interval = [draws[int(len(draws)*p)] for p in (.025, .975)]
    return dict(weight=weight, train=len(train), periods=periods, interval=interval,
                aligned=len(gaps[True]), against=len(gaps[False]),
                sameGap=100*mean(gaps[True]), oppositeGap=100*mean(gaps[False]),
                base=compound([x["base"]/100 for x in periods]),
                dynamic=compound([x["dynamic"]/100 for x in periods]))


def structure_study(history, rows, quarters):
    if not quarters:
        return None
    first = max(rows[0]["ts"], quarters[0]["ts"])
    last = quarters[-1]["ts"] + QUARTER
    selected = [r for r in rows if first <= r["ts"] and r["ts"] + HOUR <= last and r["mtf"]["swing"]]
    if not selected:
        return None
    begin = (selected[0]["ts"] - history[0]["ts"]) // HOUR
    bars = history[begin:begin+len(selected)]
    plans = entries(bars, selected, quarters, history, begin)
    result = {}
    splits = {}
    environment = None
    for mode, direction in (("both", 0), ("long", 1), ("short", -1)):
        tests = []
        baseline = {}
        for key, orders in plans.items():
            metrics, closed = simulate(bars, selected, orders, key, direction)
            if key == "A":
                baseline = closed
            if key == "C" and mode == "both":
                environment = environment_test(selected, baseline, closed)
            if key in ("B", "C"):
                matched = [order for order in orders if order[3] in closed and order[3] in baseline]
                missed = [baseline[t] for t in baseline.keys() - closed.keys()]
                improvements = []
                for _, side, price, stamp, _ in matched:
                    index = (stamp - HOUR - bars[0]["ts"]) // HOUR
                    improvements.append(100*side*(1-price/bars[index]["c"]))
                metrics.update(matched=len(matched), missed=len(missed),
                               directNet=compound([baseline[o[3]] for o in matched]),
                               waitNet=compound([closed[o[3]] for o in matched]),
                               missedNet=compound(missed),
                               missedWinners=sum(x > 0 for x in missed),
                               missedBig=sum(x >= .03 for x in missed),
                               avoided=sum(x < 0 for x in missed),
                               delay=median(o[4] for o in matched) if matched else None,
                               improvement=mean(improvements) if matched else None,
                               better=mean(x > 0 for x in improvements) if matched else None)
            tests.append(metrics)
        result[mode] = tests
        splits[mode] = {name: split_study(bars, selected, plans, direction, filtered)
                        for name, filtered in (("all", False), ("early", True))}
    return dict(start=selected[0]["ts"], end=selected[-1]["ts"], modes=result, splits=splits, environment=environment)
