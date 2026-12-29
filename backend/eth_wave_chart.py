"""Read-only ETH wave replay for the chart."""
from bisect import bisect_left
from functools import lru_cache

from fastapi import APIRouter, HTTPException

from research_eth_tfm import SPLIT, STEP, aligned_history, replay, signals


router = APIRouter(prefix='/api/eth-wave', tags=['ETH wave chart'])


@lru_cache(maxsize=1)
def history():
    rows = aligned_history()
    start = bisect_left(rows, SPLIT, key=lambda row: row[0])
    structures = {}
    orders = signals(rows, 1, structures)['E+TFM weights']
    fills = []
    replay(rows, orders, start, len(rows), .0007, reduce_streak=True, fills=fills)
    trades = [dict(**fill, **structures[fill['entryIndex']],
                   entryTime=rows[fill['entryIndex']][0], exitTime=rows[fill['exitIndex']][0])
              for fill in fills]
    return rows, trades


@router.get('/history')
def wave_history(trade: int | None = None):
    try:
        rows, trades = history()
    except (OSError, ValueError) as exc:
        raise HTTPException(503, 'ETH 历史 K 线不可用') from exc
    if trade is None:
        selected = next((item for item in reversed(trades) if item['reason'] != '样本结束'),
                        trades[-1] if trades else None)
    else:
        index = bisect_left(trades, trade, key=lambda item: item['entryTime'])
        if index == len(trades) or trades[index]['entryTime'] != trade:
            raise HTTPException(404, '找不到这笔模拟成交')
        selected = trades[index]
    if selected:
        first_point = selected['points'][0]['time']
        first = max(0, bisect_left(rows, first_point, key=lambda row: row[0]) - 65)
        end = min(len(rows), selected['exitIndex'] + 66)
    else:
        first, end = max(0, len(rows) - 200), len(rows)
    return dict(
        candles=[dict(time=t // 1000, open=o, high=h, low=l, close=c)
                 for t, o, h, l, c in rows[first:end]],
        trades=list(reversed(trades)), selected=selected['entryTime'] if selected else None,
        start=SPLIT, end=rows[-1][0] + STEP,
    )
