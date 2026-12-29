"""Persistent forward simulation for the standalone 15m wave page."""
import asyncio
from contextlib import closing
import json
import math
from pathlib import Path
import re
import sqlite3
from typing import Literal

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field

from eth_service import now_ms, public
from research_eth_tfm import FEE, PAPER_SLIPPAGE, STEP, paper_entry, paper_exit, paper_pnl, signals, turns


DB = Path(__file__).with_name('wave-replay-paper.sqlite3')
router = APIRouter(prefix='/api/eth-wave/paper', tags=['15m wave forward paper'])


class Command(BaseModel):
    action: Literal['start', 'stop', 'flat', 'reset']
    revision: int = Field(ge=0)
    symbol: str = Field(default='ETHUSDT', max_length=24)
    amount: float = Field(default=10000, ge=1, le=100_000_000)


def initial(symbol='ETHUSDT', amount=10000, revision=0):
    return dict(symbol=symbol, initial=amount, cash=amount, equity=amount, peak=amount,
                maxDrawdown=0, fees=0, revision=revision, enabled=False, started=None,
                firstEntry=None, lastClosed=None, lastEntryCheck=None, position=None,
                trades=[], streak=0, error='', price=None, wins=0, closed=0)


def transaction(change=None):
    with closing(sqlite3.connect(DB, timeout=10)) as conn, conn:
        conn.execute('CREATE TABLE IF NOT EXISTS account(id INTEGER PRIMARY KEY, data TEXT NOT NULL)')
        if change:
            conn.execute('BEGIN IMMEDIATE')
        row = conn.execute('SELECT data FROM account WHERE id=1').fetchone()
        account = json.loads(row[0]) if row else initial()
        if change and change(account) is not False:
            conn.execute('INSERT OR REPLACE INTO account VALUES(1,?)',
                         (json.dumps(account, ensure_ascii=False, allow_nan=False),))
        return account


def market(symbol):
    payload = public(f'klines?symbol={symbol}&interval=15m&limit=1500')
    rows = [(int(r[0]), *map(float, r[1:5])) for r in payload]
    if (not rows or any(t % STEP or not all(math.isfinite(v) for v in (o,h,l,c))
                        or not 0 < l <= min(o,c) <= max(o,c) <= h for t,o,h,l,c in rows)
            or any(b[0]-a[0] != STEP for a,b in zip(rows,rows[1:]))
            or rows[-1][0] != now_ms() // STEP * STEP):
        raise ValueError('等待连续的最新 15 分钟行情')
    return rows


def mark(a, price):
    p = a['position']
    pnl = paper_pnl(p['side'], p['entry'], p['qty'], price, PAPER_SLIPPAGE)[1] if p else 0
    a['equity'] = a['cash'] + pnl
    a['peak'] = max(a['peak'], a['equity'])
    a['maxDrawdown'] = max(a['maxDrawdown'], 1 - a['equity'] / a['peak'])
    a['price'] = price


def close(a, reference, reason, timestamp):
    position = a['position']
    price, pnl, fee = paper_pnl(position['side'], position['entry'], position['qty'], reference, PAPER_SLIPPAGE)
    a['cash'] += pnl
    a['fees'] += fee - position['entryFee']
    a['closed'] += 1
    a['wins'] += pnl > 0
    a['streak'] = a['streak'] + 1 if pnl < 0 else 0
    trade = {**position, 'exit': price, 'exitTime': timestamp, 'pnl': pnl, 'fee': fee, 'reason': reason}
    a['trades'].insert(0, trade)
    a['position'] = None


def apply(a, rows, now):
    opening_time, opening, *_ = rows[-1]
    if opening_time != now // STEP * STEP or (a['lastClosed'] is not None and opening_time <= a['lastClosed']):
        raise ValueError('行情已过期，等待下一次更新')
    position = a['position']
    if position:
        first = max(position['entryTime'], (a['lastClosed'] or 0) + STEP)
        if first < rows[0][0]:
            raise ValueError('停机超过行情覆盖范围，请核对持仓后手动平仓')
        for row in rows[(first - rows[0][0]) // STEP:-1]:
            reference, reason = paper_exit(row, position['side'], position['stop'], position['target'])
            if reference is not None:
                close(a, reference, reason, row[0])
            mark(a, row[4])
            if reference is not None:
                break
    a['lastClosed'] = opening_time - STEP
    if opening_time != a['lastEntryCheck']:
        a['lastEntryCheck'] = opening_time
        if (a['enabled'] and a['position'] is None and opening_time >= a['firstEntry']
                and now - opening_time < 120_000):
            structures = {}
            orders = signals(rows, 1, structures)['E+TFM weights']
            index = len(rows) - 1
            if index in orders:
                entry = paper_entry(orders[index], opening, a['cash'], PAPER_SLIPPAGE, a['streak'])
                if entry:
                    side, stop, target, fill, qty, weight, _ = entry
                    fee = fill * qty * FEE
                    a['fees'] += fee
                    a['position'] = dict(side=side, stop=stop, target=target, entry=fill,
                                         qty=qty, weight=weight, entryFee=fee, entryTime=opening_time,
                                         **structures[index])
    mark(a, rows[-1][4])
    a['error'] = ''
    a['revision'] += 1


def view(a):
    return {**a, 'trades': a['trades'][:100]}


@router.get('')
def status(response: Response):
    response.headers['Cache-Control'] = 'no-store'
    return view(transaction())


@router.post('')
def control(body: Command, request: Request):
    if request.headers.get('sec-fetch-site') == 'cross-site':
        raise HTTPException(403, '请使用同源页面')
    before = transaction()
    # Validate the requested contract before creating the forward run.
    symbol = (before['symbol'] if before['started'] is not None else body.symbol).strip().upper()
    try:
        if body.action in ('start', 'reset') and (not re.fullmatch(r'[A-Z0-9]{1,20}USDT', body.symbol)
                                                  or not math.isfinite(body.amount)):
            raise ValueError('请输入有效交易对和起始资金')
        if body.revision != before['revision']:
            raise ValueError('账户已更新，请刷新后重试')
        if body.action == 'start':
            rows = market(symbol)
            if len(turns(rows[:-1])[0]) < 64:
                raise ValueError('该交易对历史转折不足，暂不能启动')
        if body.action == 'flat' and before['position']:
            quote = public('ticker/price?symbol=' + symbol)
            quote_at, price = int(quote['time']), float(quote['price'])
            if quote['symbol'] != symbol or not 0 < price < math.inf or abs(now_ms()-quote_at) > 60_000:
                raise ValueError('最新成交价不可用，请稍后重试')

        def change(a):
            if a['revision'] != body.revision:
                raise ValueError('账户已更新，请刷新后重试')
            if body.action == 'reset':
                if a['enabled'] or a['position']:
                    raise ValueError('请先停止模拟并平仓')
                a.update(initial(body.symbol, body.amount, a['revision'] + 1))
                return
            if body.action == 'start' and not a['enabled']:
                if a['started'] is None:
                    a.update(initial(symbol, body.amount, a['revision']))
                now = now_ms()
                a.update(enabled=True, started=a['started'] or now, firstEntry=(now // STEP + 1) * STEP, error='')
            elif body.action in ('stop', 'flat'):
                a['enabled'] = False
                if body.action == 'flat' and a['position']:
                    close(a, price, '手动模拟平仓', quote_at)
                    mark(a, price)
            a['revision'] += 1

        return view(transaction(change))
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    except (OSError, KeyError, TypeError, IndexError) as exc:
        raise HTTPException(502, '币安行情暂不可用，请核对交易对后重试') from exc


def poll():
    before = transaction()
    if not (before['enabled'] or before['position']):
        return
    error = ''
    try:
        rows = market(before['symbol'])
    except ValueError as exc:
        error = str(exc)
    except (OSError, KeyError, TypeError, IndexError):
        error = '币安行情暂不可用，后台将重试'

    def change(a):
        if a['revision'] != before['revision']:
            return False
        if not error:
            try:
                apply(a, rows, now_ms())
            except ValueError as exc:
                a['error'] = str(exc)
        else:
            a['error'] = error

    transaction(change)


async def worker():
    while True:
        try:
            await asyncio.to_thread(poll)
        except sqlite3.Error:
            # A later poll retries a transient database failure.
            pass
        await asyncio.sleep(min(30, (STEP - now_ms() % STEP) / 1000 + 1))
