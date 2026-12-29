"""Read-only 15-minute wave replay for Binance USDT perpetuals."""
from bisect import bisect_left
from functools import lru_cache
import math
import re
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode

from fastapi import APIRouter, HTTPException

from eth_service import now_ms, public
from research_eth_tfm import DATA, SPLIT, STEP, aligned_history, replay, signals


router = APIRouter(prefix='/api/eth-wave', tags=['ETH wave chart'])
ARCHIVES = {'ETHUSDT': DATA, 'BTCUSDT': DATA.with_name('BTC_2025_2026_15m.json')}


def replay_history(rows, start):
    structures = {}
    orders = signals(rows, 1, structures)['E+TFM weights']
    fills = []
    replay(rows, orders, start, len(rows), .0007, reduce_streak=True, fills=fills)
    trades = [dict(**fill, **structures[fill['entryIndex']],
                   entryTime=rows[fill['entryIndex']][0], exitTime=rows[fill['exitIndex']][0])
              for fill in fills]
    return rows, trades, rows[start][0]


@lru_cache(maxsize=len(ARCHIVES))
def archive_history(symbol):
    rows = aligned_history(ARCHIVES[symbol])
    start = bisect_left(rows, SPLIT, key=lambda row: row[0])
    return replay_history(rows, start)


@lru_cache(maxsize=24)
def market_history(symbol, end):
    # Retain the same snapshot while navigating between trades.
    query = urlencode(dict(symbol=symbol, interval='15m', limit=1500, endTime=end-1))
    payload = public('klines?' + query)
    rows = [(int(r[0]), *map(float, r[1:5])) for r in payload if int(r[6]) < end]
    if not rows or any(t % STEP or not all(math.isfinite(v) and v > 0 for v in values)
                       for t, *values in rows):
        raise ValueError('行情为空或价格异常')
    if any(b[0] - a[0] != STEP for a, b in zip(rows, rows[1:])):
        raise ValueError('K 线时间不连续')
    start = min(300, len(rows) - 1)
    return replay_history(rows, start)


@router.get('/history')
def wave_history(trade: int | None = None, symbol: str = 'ETHUSDT', snapshot: int | None = None):
    symbol = symbol.strip().upper()
    if not re.fullmatch(r'[A-Z0-9]{1,20}USDT', symbol):
        raise HTTPException(400, '请输入币安 USDT 永续交易对，例如 SOLUSDT')
    archived = symbol in ARCHIVES
    latest = now_ms() // STEP * STEP
    end_time = None if archived else latest if snapshot is None else snapshot
    if end_time is not None and (end_time % STEP or not latest - 7 * 96 * STEP <= end_time <= latest):
        raise HTTPException(400, '行情快照已过期，请重新加载品种')
    try:
        rows, trades, start = archive_history(symbol) if archived else market_history(symbol, end_time)
    except HTTPError as exc:
        if exc.code == 400:
            raise HTTPException(404, '币安未返回该交易对，请核对永续合约代码') from exc
        raise HTTPException(502, '币安行情暂不可用，请稍后重试') from exc
    except (OSError, ValueError, IndexError, TypeError, URLError) as exc:
        raise HTTPException(503, f'{symbol} 历史 K 线不可用') from exc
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
        start=start, end=rows[-1][0] + STEP, symbol=symbol, snapshot=end_time,
        source='本地历史数据' if archived else '币安永续近期行情',
    )
