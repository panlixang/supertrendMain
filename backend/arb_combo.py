"""A11 public cross-venue convergence + funding simulation. No order endpoints."""
import asyncio
import csv
import io
import json
import logging
import math
import sqlite3
from contextlib import closing
from pathlib import Path

from fastapi import APIRouter, Response
from fastapi.responses import StreamingResponse

import arb_radar as radar
import radar_feed as feed
import strategy_storage
from strategy_archive import record

router = APIRouter(prefix='/api/arb')
DB = Path(__file__).with_name('arb-combo.sqlite3')
DAY = 86400000
CAP = 100
MARGIN = 250  # isolated simulation budget per venue
CACHE = {}
LATEST = {'at': 0}


def daily(v, now):
    e, symbol = v['ex'], v['symbol']
    day = now // DAY * DAY
    key = (e, symbol)
    if key in CACHE and CACHE[key][0] == day:
        return CACHE[key][1]
    url = {
        'bn': feed.bn+'klines?interval=1d&limit=91&symbol=',
        'ok': feed.ok+'market/candles?bar=1Dutc&limit=91&instId=',
        'bg': feed.bg+'candles?productType=USDT-FUTURES&granularity=1Dutc&limit=91&symbol=',
    }[e]
    rows = {int(x[0]): x for x in feed.get(url+symbol) if e != 'ok' or x[8] == '1'}
    # Require 90 complete UTC days, irrespective of exchange listing metadata.
    days = [rows[day-i*DAY] for i in range(1, 91)]
    series = []
    for x in days[:30]:
        op, hi, lo, close = map(float, x[1:5])
        volume = float(x[6 if e == 'bg' else 7])
        if not (0 < lo <= min(op, close) <= max(op, close) <= hi
                and math.isfinite(hi) and math.isfinite(volume) and volume > 0):
            raise ValueError('invalid candle')
        series.append((close, (hi/lo-1)*100, volume))
    CACHE[key] = day, series
    return series


def liquidity(book, unit):
    depths = []
    for side in ('bids', 'asks'):
        best = float(book[side][0][0])
        depths.append(sum(float(px)*float(size)*float(unit) for px, size, *_ in book[side]
                          if abs(float(px)/best-1) <= .005))
    return min(depths)


def assess(r, pairs, books, history, now):
    c, l, s = radar.route(r)
    a, b = [books[c+'_'+e] for e in (l, s)]
    venues = [pairs[c][e] for e in (l, s)]
    depth = min(liquidity(book, v['unit']) for book, v in zip((a, b), venues))
    if any(float(book['asks'][0][0]) < float(book['bids'][0][0]) for book in (a, b)):
        raise ValueError('crossed')
    x = feed.calc(r, pairs, books, CAP, now)
    mid = (x['buy']+x['sell']+x['closeLong']+x['closeShort'])/4
    entry = (x['sell']-x['buy'])/mid*10000
    # Equal exit midpoints; entry already crosses both books.
    edge = x['basisBp'] + x['netBp']
    value = mid*x['qty']
    residual = MARGIN - x['qty']*x['sell']*1.1  # +100%, 5% reserve on stressed value
    x.update(depth=depth, entryBp=entry, edge=edge, expected=edge*value/10000,
             residual=residual, minutes=(r['settle']-now)/60000,
             shockLoss=value*.2, status='缺少连续 90 天日线')
    if any((c, e) not in history for e in (l, s)):
        return x
    left, right = [history[c, e] for e in (l, s)]
    swing = max(d[1] for d in left+right)
    volume = min(left[0][2], right[0][2])
    gap = max(abs(y[0]/z[0]-1)*100 for y, z in zip(right, left))
    rate = max(abs(r['longBp']), abs(r['shortBp']))
    points = round(30*min(1, swing/70) + 25*min(1, gap/5) +
                   20*min(1, 100000/max(depth, 1)) + 15*min(1, rate/100) +
                   10*min(1, 30000000/volume))
    stress = edge - .25*max(0, r['fundBp']) - max(10, gap*100, x['widthBp'])
    x.update(swing=swing, volume=volume, gap=gap, risk=points, stress=stress)
    checks = [
        (0 < abs(venues[0]['ft']-venues[1]['ft']) <= 60000, '两次结算间隔过短'),
        (residual <= 0 or x['qty']*max(x['buy'], x['sell']) > CAP+1e-6, '保证金或预算不足'),
        (swing >= 70 or gap >= 5 or rate >= 100, '极端波动或费率'),
        (depth < 100000 or volume < 30000000 or x['widthBp'] > 10, '流动性不足'),
        (points > 50, '风险分过高'),
        (not 2 <= x['minutes'] <= 30, '等待结算窗口'),
        (entry <= 0 or r['fundBp'] <= 0, '价差与费差未同时为正'),
        (edge < 20 or stress <= 0, '压力后空间不足'),
    ]
    x['status'] = next((msg for reject, msg in checks if reject), '通过')
    return x


def scan(source, position):
    stamp, pairs = source
    now = feed.ms()
    if now-stamp > 45000:
        pairs = {}
    rows = feed.candidates(pairs, now)
    both = [r for r in rows if r['entryBp'] > 0 and r['fundBp'] > 0]
    def rank(r):
        return (2 <= r['minutes'] <= 30, r['entryBp']+r['fundBp'])
    selected = sorted(both or rows, key=rank, reverse=True)[:8]
    if position:
        held = radar.route(position)
        selected += [r for r in rows if radar.route(r) == held and r not in selected]
    keys = {(r['coin'], r[k]) for r in selected for k in ('long', 'short')}
    if position:
        keys.update((position['coin'], position[k]) for k in ('long', 'short'))
    history = radar.collect(keys, lambda k: daily(pairs[k[0]][k[1]], now))
    raw = radar.collect(keys, lambda k: feed.book((k[0], pairs[k[0]][k[1]])))
    books = {c+'_'+e: book for (c, e), book in raw.items()}
    end = feed.ms()
    checked = []
    for r in selected:
        try:
            x = assess(r, pairs, books, history, end)
            if end-stamp > 45000 or any(abs(end-pairs[r['coin']][r[k]]['time']) > 45000
                                        for k in ('long', 'short')):
                x['status'] = '报价过期'
            checked.append(x)
        except (ArithmeticError, KeyError, IndexError, TypeError, ValueError):
            continue
    snap = dict(at=end, directions=len(rows), both=len(both), skipped=len(selected)-len(checked),
                sources={e: sum(e in g for g in pairs.values()) for e in ('bn', 'ok', 'bg')},
                checked=sorted(checked, key=lambda x: -x['edge']), warning='')
    return snap, pairs, books


def advance(state, snap, pairs, books):
    now = snap['at']
    old = state['streak'] if 0 < now-state['last'] <= 60000 else {}
    state.update(last=now, streak={}, used={c:t for c,t in state['used'].items() if t > now})
    candidates = []
    for r in snap['checked']:
        if r['status'] == '通过' and r['coin'] in state['used']:
            r['status'] = '本期已模拟'
        if r['status'] == '通过':
            key = '|'.join(radar.route(r)) + str(r['settle'])
            r['count'] = state['streak'][key] = old.get(key, 0)+1
            if r['count'] >= 3:
                candidates.append(r)
    p = state['position']
    if p:
        if now >= p['settle'] and not p['settled']:
            p['settled'] = True
            p['uncertain'] = p['settle']-p['forecastAt'] > 60000
            if not p['uncertain']:
                p['funding'] = p['forecast']
        try:
            radar.measure(p, pairs, books, now)
        except (KeyError, IndexError, ValueError, ArithmeticError):
            snap['warning'] = '持仓盘口缺失，保留上次估值，恢复后再模拟退出'
            return
        r = next((x for x in snap['checked'] if radar.route(x) == radar.route(p)), None)
        reason = ''
        if p['net'] <= -.01*p['notional'] or p['worstLeg'] <= -.04:
            reason = '组合或单腿止损'
        elif p['settled']:
            reason = '结算后退出'
        elif not r or r['settle'] != p['settle'] or r['fundBp'] <= 0:
            reason = '费差反转或结算异常'
        elif r['status'] not in ('通过', '本期已模拟', '等待结算窗口', '压力后空间不足', '价差与费差未同时为正'):
            reason = '风险上升'
        elif p['closeLong'] >= p['closeShort'] and p['net'] > 0:
            reason = '价差收敛'
        else:
            p.update(forecast=r['fundBp']*p['notional']/10000, forecastAt=now)
        if reason:
            p.update(exit=now, reason=reason)
            state['closed'].insert(0, p)
            del state['closed'][100:]
            state['position'] = None
            state['total'] += 1
            state['won'] += int(p['net'] > 0)
            state['fees'] += p['fee']
            state['pnl'] += p['net']
    elif candidates:
        r = max(candidates, key=lambda x: x['stress'])
        p = {k:r[k] for k in ('coin','long','short','settle','buy','sell','qty','risk')}
        nominal = p['qty']*(p['buy']+p['sell'])/2
        p.update(entry=now, funding=0, settled=False, uncertain=False, forecastAt=now,
                 notional=nominal, forecast=r['fundBp']*nominal/10000)
        radar.measure(p, pairs, books, now)
        state['position'] = p
        state['used'][p['coin']] = p['settle']
    equity = state['pnl'] + (state['position'] or {}).get('net', 0)
    state['peak'] = max(state['peak'], equity)
    state['dd'] = max(state['dd'], state['peak']-equity)


def backup(now):
    return strategy_storage.backup(DB,now)


def cycle(source):
    global LATEST
    with closing(sqlite3.connect(DB)) as db, db:
        db.execute('CREATE TABLE IF NOT EXISTS paper(id INTEGER PRIMARY KEY, data TEXT)')
        db.execute('CREATE TABLE IF NOT EXISTS samples(minute INTEGER PRIMARY KEY, data TEXT)')
        db.execute('CREATE TABLE IF NOT EXISTS trades(id INTEGER PRIMARY KEY, data TEXT NOT NULL)')
        row = db.execute('SELECT data FROM paper WHERE id=1').fetchone()
        state = json.loads(row[0]) if row else radar.empty()
        snap, pairs, books = scan(source, state['position'])
        before = state['total']
        if not state.get('archived'):
            # The original ledger may have already discarded trades older than 100.
            db.executemany('INSERT OR IGNORE INTO trades VALUES(?,?)',
                           ((before-i, json.dumps(p, allow_nan=False))
                            for i, p in enumerate(state['closed'])))
            state['archived'] = True
        advance(state, snap, pairs, books)
        if snap['checked']:
            record(db,'A11','review',snap['at'],snap['checked'])
        if state['position']:
            record(db,'A11','position',snap['at'],state['position'])
        if state['total'] > before:
            db.execute('INSERT INTO trades VALUES(?,?)',
                       (state['total'], json.dumps(state['closed'][0], allow_nan=False)))
        minute = snap['at']//60000
        if snap['checked']:
            db.execute('INSERT OR REPLACE INTO samples VALUES(?,?)',
                       (minute, json.dumps(snap['checked'], allow_nan=False)))
        snap['savedTrades'] = db.execute('SELECT count(*) FROM trades').fetchone()[0]
        snap['sampleMinute'] = db.execute('SELECT max(minute) FROM samples').fetchone()[0]
        db.execute('INSERT OR REPLACE INTO paper VALUES(1,?)', (json.dumps(state, allow_nan=False),))
    try:
        snap['backupAt'] = backup(snap['at'])
        strategy_storage.ERRORS.pop('A11',None)
    except (sqlite3.Error, OSError):
        logging.exception('A11 backup failed')
        snap['backupError'] = True
        strategy_storage.ERRORS['A11'] = '备份失败，请检查日志'
    LATEST = dict(snap, account=state)


def trade_csv():
    fields = 'entry exit coin long short qty buy sell closeLong closeShort risk settle gross funding uncertain fee slippage net reason'.split()
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(['id', *fields])
    yield '\ufeff' + buf.getvalue()
    if not DB.exists():
        return
    last = 0
    with closing(sqlite3.connect(DB)) as db:
        limit = db.execute('SELECT max(id) FROM trades').fetchone()[0] or 0
        while last < limit:
            rows = db.execute('SELECT id,data FROM trades WHERE id>? AND id<=? ORDER BY id LIMIT 500',
                              (last, limit)).fetchall()
            if not rows:
                break
            buf.seek(0)
            buf.truncate()
            for last, raw in rows:
                p = json.loads(raw)
                writer.writerow([last, *(feed.stamp(p[k]) if k in ('entry','exit','settle')
                                         else p.get(k) for k in fields)])
            yield buf.getvalue()


@router.get('/combo/trades.csv')
def export():
    return StreamingResponse(trade_csv(), media_type='text/csv', headers={
        'Content-Disposition': 'attachment; filename="A11-trades.csv"', 'Cache-Control': 'no-store'})


@router.get('/combo')
def view(response: Response):
    response.headers['Cache-Control'] = 'no-store'
    return LATEST


async def worker():
    global LATEST
    last = 0
    while True:
        source = radar.PUBLIC_PAIRS
        if source[0] != last:
            last = source[0]
            try:
                await asyncio.to_thread(cycle, source)
            except Exception:
                logging.exception('A11 scan failed')
                LATEST = dict(LATEST, warning='本轮扫描或写入失败，请检查磁盘空间与后台日志')
        await asyncio.sleep(2)
