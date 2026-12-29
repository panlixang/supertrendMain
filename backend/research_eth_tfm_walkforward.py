"""Quarterly forward checks of ETH 15m wave filters, with BTC as a transfer check."""
from bisect import bisect_left
from datetime import datetime, timezone
from math import prod

from research_eth_tfm import DATA, aligned_history, replay, signals, strong_confirmation, target_room


BASELINE = 'Baseline'
WINDOWS = ('2025-02-01', '2025-05-01', '2025-08-01', '2025-11-01', '2026-02-01',
           '2026-05-01', '2026-08-01', '2026-11-01')
COSTS = (.0007, .0012)


def candidates(rows):
    structures = {}
    baseline = signals(rows, 1, structures)['E+TFM weights']
    names = ('Room >= 1%', 'Body >= 50%', 'Break D', 'Depth 38.2-62%', 'Contracting B/D and C/E')
    orders = {BASELINE: baseline, **{name: {} for name in names}}
    for i, order in baseline.items():
        side = order[0]
        origin, top, a, b, c, d, e = [side * p['price'] for p in structures[i]['points']]
        depth = (top - min(a, c, e)) / (top - origin)
        checks = (target_room(order, rows[i - 1][4]) >= .01,
                  strong_confirmation(side, rows[i - 1]),
                  side * rows[i - 1][4] > d,
                  .382 <= depth <= .62,
                  d < b and e > c)
        for name, accepted in zip(names, checks):
            if accepted:
                orders[name][i] = order
    return orders


def date_index(rows, date):
    stamp = int(datetime.fromisoformat(date).replace(tzinfo=timezone.utc).timestamp() * 1000)
    return bisect_left(rows, stamp, key=lambda row: row[0])


def results(rows, orders, start, end):
    return {name: [replay(rows, plan, start, end, cost, reduce_streak=True) for cost in COSTS]
            for name, plan in orders.items()}


def select(training):
    """Highest stressed return among profitable plans with 30+ stressed fills and no worse drawdown."""
    baseline = training[BASELINE][1]
    eligible = [name for name, (normal, stressed) in training.items()
                if normal['net'] > 0 and stressed['net'] > 0 and stressed['n'] >= 30
                and stressed['dd'] <= baseline['dd'] and stressed['net'] > baseline['net']]
    return max(eligible, key=lambda name: training[name][1]['net'], default=BASELINE)


def summarize(windows, baseline):
    return [dict(net=round((prod(1 + pair[c]['net'] / 100 for pair in windows) - 1) * 100, 2),
                 n=sum(pair[c]['n'] for pair in windows), worst_window_dd=max(pair[c]['dd'] for pair in windows),
                 better=sum(a[c]['net'] > b[c]['net'] for a, b in zip(windows, baseline)))
            for c in range(len(COSTS))]


def main():
    eth = aligned_history()
    btc = aligned_history(DATA.with_name('BTC_2025_2026_15m.json'))
    eth_orders, btc_orders = candidates(eth), candidates(btc)
    eth_windows, btc_windows = [], []
    selected = []
    for i in range(2, len(WINDOWS) - 1):
        begin, end = WINDOWS[i:i + 2]
        eth_start, eth_end = date_index(eth, begin), date_index(eth, end)
        train = results(eth, eth_orders, date_index(eth, WINDOWS[i - 2]), eth_start)
        name = select(train)
        selected.append(name)
        eth_windows.append(results(eth, eth_orders, eth_start, eth_end))
        btc_windows.append(results(btc, btc_orders, date_index(btc, begin), date_index(btc, end)))
        print(begin, end, name, 'train', train[name][1], 'ETH', eth_windows[-1][name][1],
              'ETH baseline', eth_windows[-1][BASELINE][1], 'BTC', btc_windows[-1][name][1],
              'BTC baseline', btc_windows[-1][BASELINE][1])

    for coin, windows in (('ETH', eth_windows), ('BTC', btc_windows)):
        baseline = [window[BASELINE] for window in windows]
        print(coin, 'ETH-selected', summarize([window[name] for window, name in zip(windows, selected)], baseline))
        for name in windows[0]:
            print(coin, name, summarize([window[name] for window in windows], baseline))


if __name__ == '__main__':
    main()
