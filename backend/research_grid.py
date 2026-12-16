"""Sensitivity and chronological validation for the hourly late-entry filter."""
from itertools import product
from math import prod
from statistics import median

from research_exits import FEE

WINDOWS = (12, 24, 36, 48, 72)
AGES = (4, 6, 8, 10, 12, 16, 20)
DISTANCES = (2, 2.5, 3, 3.5, 4, 4.5, 5, 6)
DEFAULT = (24, 12, 4)
GRID = list(product(WINDOWS, AGES, DISTANCES))
ACTIVE = [p for p in GRID if p[1] < p[0]]
TRAIN = 180 * 24
TEST = 60 * 24


def neighbors(params):
    yield params
    for axis, levels in enumerate((WINDOWS, AGES, DISTANCES)):
        index = levels.index(params[axis])
        for pos in (index-1, index+1):
            if 0 <= pos < len(levels):
                point = list(params)
                point[axis] = levels[pos]
                if point[1] < point[0]:
                    yield tuple(point)


NEAR = {p: tuple(neighbors(p)) for p in ACTIVE}


def signals_for_grid(bars, rows):
    signals = []
    for i, row in enumerate(rows, len(bars)-len(rows)):
        if not row["flip"]:
            continue
        side = row["side"]
        key = "l" if side > 0 else "h"
        legs = {}
        for window in WINDOWS:
            # Iterate from newest to oldest so tied extremes use the most recent bar.
            age = max(range(1, window+1), key=lambda n: -side*bars[i-n][key])
            distance = side*(bars[i]["c"] - bars[i-age][key])
            legs[window] = (age, distance/row["atr14"] if row["atr14"] else 0.)
        signals.append((i, side, legs))
    return signals


def segments(bars, signals, start, end, settle):
    """One return multiplier per possible entry, ending at the next flip."""
    events = []
    for index, (i, side, legs) in enumerate(signals):
        if i < start or i >= end:
            continue
        following = signals[index+1][0] if index+1 < len(signals) else end
        exit_index = min(following, end-1)
        ratio = bars[exit_index]["c"] / bars[i]["c"]
        # Full history marks open positions to market like the main engine.
        # Independent rolling windows must pay for flattening at the boundary.
        fee = FEE if following < end or settle else 0.
        factor = (1-FEE) * (1 + side*(ratio-1) - fee*ratio)
        events.append((side, legs, factor))
    return events


def evaluate(events, mode, params=None):
    equity = 1.
    skip = False
    count = 0
    for side, legs, factor in events:
        if skip:
            skip = False
            continue
        if (mode == "long" and side < 0) or (mode == "short" and side > 0):
            continue
        if params:
            window, hours, threshold = params
            age, distance = legs[window]
            if age > hours and distance >= threshold:
                continue
        equity *= factor
        count += 1
        skip = mode == "close"
    return (equity-1)*100, count


def select_params(training, mode):
    scores = {p: evaluate(training, mode, p)[0] for p in ACTIVE}
    # Prefer the preset on a tie, then use deterministic grid order.
    return max(ACTIVE, key=lambda p: (median(scores[q] for q in NEAR[p]), p == DEFAULT))


def grid_study(bars, rows):
    signals = signals_for_grid(bars, rows)
    begin = len(bars) - len(rows)
    full = segments(bars, signals, begin, len(bars), False)
    folds = []
    for end in reversed(range(len(bars), begin + TRAIN + TEST - 1, -TEST)):
        start = end - TEST
        folds.append((bars[start]["ts"], bars[end-1]["ts"],
                      segments(bars, signals, start-TRAIN, start, True),
                      segments(bars, signals, start, end, True)))

    modes = {}
    for mode in ("close", "reopen", "long", "short"):
        base = evaluate(full, mode)[0]
        scores = {p: evaluate(full, mode, p)[0] for p in GRID}
        near = [scores[p] for p in NEAR[DEFAULT] if p != DEFAULT]
        tests = []
        for start, end, training, testing in folds:
            chosen = select_params(training, mode)
            selected, count = evaluate(testing, mode, chosen)
            tests.append(dict(start=start, end=end, chosen=chosen, count=count, selected=selected,
                              base=evaluate(testing, mode)[0], preset=evaluate(testing, mode, DEFAULT)[0]))
        totals = {key: 100*(prod(1 + t[key]/100 for t in tests)-1)
                  for key in ("base", "preset", "selected")} if tests else None
        modes[mode] = dict(base=base, preset=scores[DEFAULT], nearMedian=median(near),
                           nearBetter=sum(x > base for x in near), nearCount=len(near),
                           better=sum(scores[p] > base for p in ACTIVE),
                           grid=[round(scores[p], 2) for p in GRID], folds=tests, totals=totals)
    return dict(windows=WINDOWS, ages=AGES, distances=DISTANCES, active=len(ACTIVE), modes=modes)
