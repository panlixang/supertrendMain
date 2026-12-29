"""Compare individual ETH E-point changes against the same historical baseline."""
from bisect import bisect_left
from collections import Counter
from datetime import datetime, timezone

from research_eth_tfm import MIN_TARGET_ROOM, SPLIT, STEP, aggregate, aligned_history, replay, signals, target_room


def comparison_orders(rows):
    shapes = {}
    source = signals(rows, 1, shapes)
    baseline = source['E+TFM weights']
    _, hourly = aggregate(rows, 4)
    ema = []
    for _, _, _, _, close in hourly:
        ema.append(ema[-1] + (close - ema[-1]) * 2 / 21 if ema else close)

    def trend(index, side):
        hour = index // 4 - 1
        return hour >= 20 and side * (hourly[hour][4] - ema[hour]) > 0

    variants = {
        'Baseline': (baseline, {}),
        'Long only': ({i: x for i, x in baseline.items() if x[0] == 1}, {}),
        'Short only': ({i: x for i, x in baseline.items() if x[0] == -1}, {}),
        'Aligned with hourly EMA20': ({i: x for i, x in baseline.items() if trend(i, x[0])}, {}),
        'No consecutive-loss cut': (baseline, {'reduce_streak': False}),
        'No wave classification cut': (source['E'], {}),
        'Exit after 24h': (baseline, {'max_bars': 96}),
        'Exit after 48h': (baseline, {'max_bars': 192}),
        'Breakeven after 0.5R close': (baseline, {'breakeven_r': .5}),
        'Breakeven after 1R close': (baseline, {'breakeven_r': 1.}),
    }
    for label in ('Minimum 1R at confirmation', 'E stop with 0.1-wave buffer', '0.75-wave target',
                  '1.25-wave target', 'At least 1% to target', 'At least 2% to target'):
        variants[label] = ({}, {})
    for i, (side, stop, target, weight) in baseline.items():
        points = shapes[i]['points']
        end = points[-1]['price']
        amplitude = abs(points[1]['price'] - stop)
        confirmation_close = rows[i - 1][4]
        if side * (target - confirmation_close) >= side * (confirmation_close - stop):
            variants['Minimum 1R at confirmation'][0][i] = side, stop, target, weight
        room = target_room((side, stop, target, weight), confirmation_close)
        for label, minimum in (('At least 1% to target', MIN_TARGET_ROOM), ('At least 2% to target', .02)):
            if room >= minimum:
                variants[label][0][i] = side, stop, target, weight
        variants['E stop with 0.1-wave buffer'][0][i] = side, end - side * .1 * amplitude, target, weight
        variants['0.75-wave target'][0][i] = side, stop, end + side * .75 * amplitude, weight
        variants['1.25-wave target'][0][i] = side, stop, end + side * 1.25 * amplitude, weight
    return variants


def main():
    rows = aligned_history()
    stamps = [r[0] for r in rows]
    split = bisect_left(stamps, SPLIT)
    start = 30 * 24 * 4
    late = bisect_left(stamps, int(datetime(2026, 10, 1, tzinfo=timezone.utc).timestamp() * 1000))
    for name, (orders, options) in comparison_orders(rows).items():
        opts = {'reduce_streak': True, **options}
        results = [replay(rows, orders, lo, hi, cost, **opts) for lo, hi, cost in (
            (start, split, .0007), (split, len(rows), .0007), (split, len(rows), .0012),
            (split, late, .0007), (late, len(rows), .0007), (start, split, .0012))]
        print(name, *results, sep=' | ')
        if name == 'Baseline':
            fills = []
            replay(rows, orders, split, len(rows), .0007, fills=fills, **opts)
            print('Baseline diagnostics:', Counter(t['reason'] for t in fills),
                  'mean account return per trade', sum(t['gain'] for t in fills)/len(fills),
                  'win rate', sum(t['gain'] > 0 for t in fills)/len(fills),
                  'hold hours (average)', sum((t['exitIndex']-t['entryIndex'])*STEP/3_600_000
                                              for t in fills)/len(fills))


if __name__ == '__main__':
    main()
