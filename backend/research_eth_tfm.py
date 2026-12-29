"""Offline ETH TFM comparison. Run from the workspace with python backend/research_eth_tfm.py."""
from bisect import bisect_right
from datetime import datetime, timezone
import json
from pathlib import Path

from wave_strategy import category, main_form, timing, turns


STEP = 900_000
FEE = .0005
PAPER_SLIPPAGE = .0002
MIN_TARGET_ROOM = .01
SPLIT = int(datetime(2026, 5, 4, tzinfo=timezone.utc).timestamp() * 1000)
DATA = Path(__file__).resolve().parent / 'backtest/data/ETH_2025_2026_15m.json'
PLANS = ('E', 'E+TFM weights', 'E+simple proxy', 'E+15m', 'C', 'C+half', '62%+half', '78.6%')


def load(path=DATA):
    rows = [(r['ts'], r['o'], r['h'], r['l'], r['c']) for r in json.loads(path.read_bytes())]
    if any(y[0] - x[0] != STEP for x, y in zip(rows, rows[1:])):
        raise ValueError('Expected contiguous 15m history')
    return rows


def aggregate(rows, size):
    offset = (-rows[0][0] // STEP) % size
    bars = []
    for i in range(offset, len(rows) - size + 1, size):
        part = rows[i:i + size]
        bars.append((part[0][0], part[0][1], max(x[2] for x in part),
                     min(x[3] for x in part), part[-1][4]))
    return offset, bars


def ordered(points, rows, offset, size, side):
    for j, (a, b) in enumerate(zip(points, points[1:])):
        if a[1] != b[1]:
            continue
        part = rows[offset + size * a[1]:offset + size * (a[1] + 1)]
        rising = side * (-1 if j % 2 == 0 else 1) > 0
        first = [i for i, row in enumerate(part) if row[3 if rising else 2] == a[0]]
        second = [i for i, row in enumerate(part) if row[2 if rising else 3] == b[0]]
        if len(first) != 1 or len(second) != 1 or first[0] >= second[0]:
            return False
    return True


def complex_impulse(points, confirmed, end, left, right, base, top, side):
    # A mechanical proxy for a nested five- or seven-segment directional impulse.
    start = bisect_right(confirmed, left - 1, 0, end)
    pivots = [(side * price, index) for price, index, _ in points[start:end]
              if left <= index < right]
    starts = [j for j, (price, _) in enumerate(pivots) if price == base]
    ends = [j for j, (price, _) in enumerate(pivots) if price == top]
    if len(starts) != 1 or len(ends) != 1 or starts[0] >= ends[0]:
        return False
    interior = pivots[starts[0] + 1:ends[0]]
    values = [v for v, _ in interior]
    if len(values) not in (4, 6) or len({i for _, i in interior}) != len(values):
        return False
    return (all(base < v < top for v in values)
            and all(a > b for a, b in zip(values[::2], values[1::2]))
            and all(a < b for a, b in zip(values, values[2:])))


def signals(rows, size, structures=None):
    offset, bars = aggregate(rows, size)
    points, _ = turns(bars)
    micro, _ = turns(rows)
    confirmed = [p[2] for p in micro]
    out = {plan: {} for plan in PLANS}
    for k in range(63, len(points)):
        side = 1 if k % 2 else -1  # turns starts upward and flips after each confirmed pivot.
        bar = points[k][2]
        fill = offset + size * (bar + 1)
        if fill >= len(rows):
            break
        end = bisect_right(confirmed, fill - 1)
        micro_side = -1 if end % 2 else 1
        close = side * bars[bar][4]
        for n in (5, 3, 1):
            window = points[k - n - 2:k + 1]
            prior, base, top, *legs = [side * p[0] for p in window]
            low = legs[-1]
            if not (top > prior and min(legs) > base and max(legs) < top and low < close < top):
                continue
            if not ordered(window, rows, offset, size, side):
                continue
            signal = side, side * base, side * (low + top - base), 1.
            if n == 5:
                out['E'][fill] = signal
                p = [side * x[0] for x in points[k - 11:k + 1]]
                outer = category(p[0] - p[1], p[2] - p[3], p[4] - p[5])
                form = main_form(points[k - 63:k + 1])
                lengths = [y[1] - x[1] for x, y in zip(window[1:], window[2:])]
                flags = [label for label, hit in (('外收缩', outer == '收缩'),
                         ('扩张七', '扩张七' in form), ('周期命中', timing(lengths))) if hit]
                out['E+TFM weights'][fill] = (*signal[:3], .5 ** len(flags))
                if structures is not None:
                    structures[fill] = dict(
                        points=[dict(time=bars[index][0], price=price)
                                for price, index, _ in window[1:]],
                        confirmBar=bars[bar][0], flags=flags,
                    )
                impulse = bars[window[1][1]:window[2][1] + 1]
                if len(impulse) in (1, 3, 4, 5) and all(side * (x[4] - x[1]) > 0 for x in impulse):
                    out['E+simple proxy'][fill] = signal
                if size > 1 and micro_side == side:
                    out['E+15m'][fill] = signal
                continue
            impulse_bars = window[2][1] - window[1][1]
            correction_bars = window[-1][1] - window[2][1]
            half = correction_bars > 0 and abs(2 * correction_bars - impulse_bars) <= 1
            if n == 3 and size > 1 and low < legs[0]:
                left = offset + size * window[1][1]
                right = offset + size * (window[2][1] + 1)
                if complex_impulse(micro, confirmed, end, left, right, base, top, side):
                    out['C'][fill] = signal
                    if half:
                        out['C+half'][fill] = signal
            if n == 1:
                for plan, level, valid in (('62%+half', .62, half), ('78.6%', .786, True)):
                    price = top - level * (top - base)
                    if valid and low <= price < close:
                        out[plan][fill] = signal
    return out


def target_room(order, confirmation_close):
    side, _, target, _ = order
    return side * (target / confirmation_close - 1)


def strong_confirmation(side, row):
    _, opening, high, low, close = row
    body = side * (close - opening)
    return body > 0 and body >= .5 * (high - low)


def paper_entry(order, opening, cash, slippage, streak):
    side, stop, target, weight = order
    entry = opening * (1 + side * slippage)
    distance = side * (entry - stop)
    if (cash <= 0 or side * (opening - stop) <= 0 or side * (target - opening) <= 0
            or distance <= 0 or side * (target - entry) <= 0):
        return None
    if streak >= 4:
        weight *= .25
    qty = weight * min(cash * .01 / distance, cash / (entry * (1 + FEE)))
    return side, stop, target, entry, qty, weight, distance


def paper_exit(row, side, stop, target):
    _, opening, high, low, _ = row
    adverse, favorable = (low, high) if side > 0 else (high, low)
    if side * (opening - stop) <= 0:
        return opening, '跳空止损'
    if side * (opening - target) >= 0:
        return target, '等幅止盈'
    if side * (adverse - stop) <= 0:
        return stop, '结构止损'
    if side * (favorable - target) >= 0:
        return target, '等幅止盈'
    return None, None


def paper_pnl(side, entry, qty, reference, slippage):
    mark = reference * (1 - side * slippage)
    fee = qty * FEE * (entry + mark)
    return mark, qty * side * (mark - entry) - fee, fee


def replay(rows, orders, start, end, friction, side_filter=0, reduce_streak=False, fills=None,
           *, max_bars=None, breakeven_r=None):
    fee = FEE
    slippage = friction - fee
    cash = peak = 1.
    drawdown = 0.
    position = None
    trades = []
    streak = 0
    for i in range(start, end):
        _, opening, _, _, close = rows[i]
        if position is None and i in orders and (not side_filter or orders[i][0] == side_filter):
            candidate = paper_entry(orders[i], opening, cash, slippage, streak if reduce_streak else 0)
            if candidate:
                position = (*candidate, i)
        value = cash
        if position is not None:
            side, stop, target, entry, qty, weight, initial_distance, entry_index = position
            exit_price, reason = paper_exit(rows[i], side, stop, target)
            if exit_price is None and max_bars is not None and i - entry_index + 1 >= max_bars:
                exit_price = close
                reason = '持仓超时'
            elif exit_price is None and i == end - 1:
                exit_price = close
                reason = '样本结束'
            mark, pnl, _ = paper_pnl(side, entry, qty, close if exit_price is None else exit_price, slippage)
            value += pnl
            if exit_price is not None:
                trades.append((side, pnl))
                if fills is not None:
                    fills.append(dict(entryIndex=entry_index, exitIndex=i, side=side, entry=entry,
                                      exit=mark, stop=stop, target=target, reason=reason,
                                      weight=weight, gain=pnl / cash))
                cash = value
                position = None
                streak = streak + 1 if pnl < 0 else 0
            elif breakeven_r is not None and side * (close - entry) >= breakeven_r * initial_distance:
                flat = entry * (1 + side * fee) / ((1 - side * fee) * (1 - side * slippage))
                if side * (flat - stop) > 0:
                    position = side, flat, target, entry, qty, weight, initial_distance, entry_index
        peak = max(peak, value)
        drawdown = max(drawdown, 1 - value / peak)
    wins = sum(pnl for _, pnl in trades if pnl > 0)
    loss = -sum(pnl for _, pnl in trades if pnl < 0)
    return dict(n=len(trades), longs=sum(d == 1 for d, _ in trades),
                net=round(100 * (cash - 1), 2), dd=round(100 * drawdown, 2),
                pf=round(wins / loss, 2) if loss else None)


def aligned_history(path=DATA):
    """Keep only complete UTC hours shared by all three signal frames."""
    rows = load(path)
    offset = (-rows[0][0] // STEP) % 4
    return rows[offset:offset + (len(rows) - offset) // 4 * 4]


def main():
    rows = aligned_history()
    stamps = [r[0] for r in rows]
    split = bisect_right(stamps, SPLIT - 1)
    # 30 days of common warmup, signals can still observe the preceding bars.
    start = 30 * 24 * 4
    print(*(datetime.fromtimestamp(t / 1000, timezone.utc).isoformat()
            for t in (stamps[start], stamps[split], stamps[-1] + STEP)))
    for size in (1, 2, 4):
        for plan, orders in signals(rows, size).items():
            if size == 1 and plan in ('E+15m', 'C', 'C+half'):
                continue
            weighted = plan == 'E+TFM weights'
            stats = [replay(rows, orders, lo, hi, cost, reduce_streak=weighted) for lo, hi, cost in (
                (start, split, .0007), (split, len(rows), .0007), (split, len(rows), .0012))]
            sides = [replay(rows, orders, split, len(rows), .0007, side, weighted) for side in (1, -1)]
            print(size * 15, plan, *stats, *sides)


if __name__ == '__main__':
    main()
