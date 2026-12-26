"""A10 public market data and offline, deterministic paper simulation only."""
import asyncio
import itertools
import json
import logging
import math
import sqlite3
from strategy_archive import ledger, record
import statistics
import zlib
from http.client import HTTPConnection
from urllib.parse import urlsplit
from urllib.request import getproxies, proxy_bypass
from contextlib import closing
from pathlib import Path

import websockets
from fastapi import APIRouter, Response
import arb_radar
import spread_stats as stats
from arb_observe import Tracker
from radar_feed import D, calc, fill, ms

router = APIRouter(prefix='/api/arb')
DB = Path(__file__).with_name('spread-paper.sqlite3')
LATEST = {'at': 0}
WINDOW = 120
CAP = 100
FEE, SLIP = .0006, .0002
VENUES = {
    'bn': 'wss://fstream.binance.com/public/ws',
    'ok': 'wss://ws.okx.com/ws/v5/public',
    'bg': 'wss://ws.bitget.com/v2/ws/public',
}


def subscribe(e, symbols):
    if e == 'bn':
        return dict(method='SUBSCRIBE', params=[s.lower()+'@depth5@500ms' for s in symbols], id=1)
    args = [dict(channel='books5', instId=s) for s in symbols]
    if e == 'bg':
        for a in args:
            a['instType'] = 'USDT-FUTURES'
    return dict(op='subscribe', args=args)


def decode(e, msg):
    if msg.get('event') == 'error' or 'code' in msg and str(msg['code']) != '0':
        raise ValueError('subscription')
    if e == 'bn':
        if msg.get('e') != 'depthUpdate':
            return
        sym, t, bids, asks = msg['s'], msg['T'], msg['b'], msg['a']
    else:
        if not msg.get('data'):
            return
        r = msg['data'][0]
        sym, t, bids, asks = msg['arg']['instId'], r['ts'], r['bids'], r['asks']
    sides = [[[str(p), str(q)] for p,q,*_ in rows[:5]] for rows in (bids, asks)]
    for side, sign in zip(sides, (-1, 1)):
        if not side or any(not math.isfinite(float(v)) or float(v)<=0 for row in side for v in row):
            raise ValueError('invalid book')
        if any(sign*(D(y[0])-D(x[0]))<=0 for x,y in zip(side,side[1:])):
            raise ValueError('order')
    if D(sides[0][0][0]) >= D(sides[1][0][0]):
        raise ValueError('crossed')
    return sym, dict(ts=int(t), bids=sides[0], asks=sides[1])


def tunnel(url):
    # websockets 14 does not use Windows' HTTP CONNECT settings automatically.
    target=urlsplit(url)
    proxy=urlsplit(getproxies().get('https',''))
    if proxy.scheme!='http' or not proxy.hostname or proxy_bypass(target.hostname):
        return {}
    conn=HTTPConnection(proxy.hostname,proxy.port or 80,timeout=8)
    try:
        conn.set_tunnel(target.hostname,target.port or 443)
        conn.connect()
        sock=conn.sock
        conn.sock=None
        sock.setblocking(False)
        return dict(sock=sock,server_hostname=target.hostname)
    finally:
        conn.close()


async def stream(e, symbols, books):
    while True:
        try:
            options=await asyncio.to_thread(tunnel,VENUES[e])
            async with websockets.connect(VENUES[e], open_timeout=8, close_timeout=2,**options) as ws:
                await ws.send(json.dumps(subscribe(e, symbols)))
                last = ms()
                while True:
                    if e!='bn' and ms()-last>18000:
                        await ws.send('ping')
                        last = ms()
                    raw = await asyncio.wait_for(ws.recv(), 12)
                    if raw == 'pong':
                        continue
                    item = decode(e, json.loads(raw))
                    if item and item[0] in symbols:
                        name, book = item
                        key = e+':'+name
                        if book['ts'] > books.get(key,{}).get('ts',0):
                            books[key] = book
        except Exception as exc:
            logging.warning('A10 %s reconnect: %s', e, type(exc).__name__)
        finally:
            for s in symbols:
                books.pop(e+':'+s, None)
        await asyncio.sleep(5)


def select(pairs, held):
    def gap(c):
        prices = [(p['bid']+p['ask'])/2 for p in pairs[c].values()]
        return max(prices)/min(prices)-1
    pool = [c for c,g in pairs.items() if len(g)>1 and c.isascii() and c.isalnum() and gap(c)<.05]
    coins = sorted(pool, key=gap, reverse=True)[:8]
    if held and held['coin'] not in coins:
        coins.append(held['coin'])
    return {c:{e:{k:str(v[k]) for k in ('symbol','step','mn','mx','unit','floor')} for e,v in pairs[c].items()}
            for c in coins if c in pairs}


def frame(t, selected, books, source):
    at, pairs = source
    rows = {}
    for c, group in selected.items():
        out = {}
        for e, spec in group.items():
            book = books.get(e+':'+spec['symbol'])
            if not book or not 0<=t-book['ts']<=1500:
                continue
            v = pairs.get(c,{}).get(e,{})
            ft = v.get('ft',0) if 0<=t-at<60000 and all(str(v.get(k))==val for k,val in spec.items()) else 0
            out[e] = dict(spec, **book, ft=ft)
        if len(out)>1:
            rows[c] = out
    return dict(t=t, rows=rows)


def empty():
    return dict(hist={}, position=None, pending=None, signals=0, skipped=0, count=0, wins=0,
                net=0, fees=0, slip=0, trades=[], events=[], last=0, gaps=0)


def quote(c, pair, a, b, t, hist):
    book = {c+'_'+e:pair[e] for e in (a,b)}
    spec = {e:dict(ex=e, **{k:D(pair[e][k]) for k in ('step','mn','mx','unit','floor')}) for e in (a,b)}
    mid = [sum(float(pair[e][side][0][0]) for side in ('asks','bids'))/2 for e in (a,b)]
    raw = 20000*(mid[1]-mid[0])/sum(mid)
    key = '|'.join([c,a,b])
    stamps = [pair[e]['ts'] for e in (a,b)]
    prior=hist.get(key,{})
    if any(n<=old for n,old in zip(stamps,prior.get('stamps',[]))):
        raise ValueError('duplicate')
    series=[row for row in prior.get('series',[]) if t-row[0]<=180000]
    prev=[row[1] for row in series]
    sign = 1 if raw>=0 else -1
    l,s = (a,b) if sign>0 else (b,a)
    q = calc(dict(coin=c,long=l,short=s,fundBp=0), {c:spec},book,CAP,t)
    if max(q['buy'],q['sell'])*q['qty']>CAP+1e-7:
        raise ValueError('cap')
    mean = statistics.fmean(prev) if prev else raw
    sd = max(1, statistics.pstdev(prev)) if prev else 1
    z = sign*(raw-mean)/sd
    edge = sign*(raw-mean)-q['widthBp']-4*(FEE+SLIP)*10000
    flips = sum((x-mean)*(y-mean)<0 for x,y in zip(prev,prev[1:]))
    reason = ('预热' if len(prev)<WINDOW else '临近结算或费率缺失' if min(pair[e]['ft'] for e in (l,s))-t<1860000
              else '回归样本不足' if flips<3 else '价差不足' if abs(raw)<40 else '偏离不足' if z<3
              else '扣费空间不足' if edge<15 else '通过')
    hist[key] = dict(stamps=stamps,series=(series+[[t,raw]])[-WINDOW:])
    return dict(coin=c,long=l,short=s,spread=abs(raw),z=z,edge=edge,status=reason,
                samples=len(prev),buy=q['buy'],sell=q['sell'],qty=q['qty'],mean=sign*mean,sd=sd)


def mark(p, pair):
    prices = [fill(pair[e][side], D(pair[e]['unit']), D(str(p['qty'])))
              for e,side in [(p['long'],'bids'),(p['short'],'asks')]]
    gross = (prices[0]-p['buy']+p['sell']-prices[1])*p['qty']
    turnover = sum(prices+[p['buy'],p['sell']])*p['qty']
    return dict(gross=gross,fee=turnover*FEE,slip=turnover*SLIP,net=gross-turnover*(FEE+SLIP),
                closeLong=prices[0],closeShort=prices[1])


def route(p):
    return p['coin'],p['long'],p['short']


def remember(x, row, outcome):
    x['events'].insert(0,dict(row,outcome=outcome,resolved=x['last']))
    del x['events'][50:]


def advance(x, f):
    t = f['t']
    if t<=x['last']:
        raise ValueError('non-monotone clock')
    if t-x['last']>3000:
        x['hist']={}
        if x['position']:
            x['position'].update(exit='采集中断',due=t)
    x['last']=t
    rows = []
    for c, pair in f['rows'].items():
        for a,b in itertools.combinations(sorted(pair),2):
            if abs(pair[a]['ts']-pair[b]['ts'])>500:
                continue
            try:
                rows.append(quote(c,pair,a,b,t,x['hist']))
            except (ValueError, ArithmeticError, IndexError, KeyError):
                continue
    x['hist']={k:v for k,v in x['hist'].items() if t-v['series'][-1][0]<=15000}
    rows.sort(key=lambda r:r['edge'],reverse=True)
    p, order = x['position'], x['pending']
    if p:
        pair=f['rows'].get(p['coin'],{})
        l,s=p['long'],p['short']
        try:
            if abs(pair[l]['ts']-pair[s]['ts'])>500:
                raise ValueError('skew')
            mtm=mark(p,pair)
        except (KeyError,ArithmeticError,ValueError):
            x['gaps']+=1
            p.update(mark=None,exit='盘口中断',due=t)
            return rows
        p['mark']=mtm
        if p.get('exit') and min(pair[e]['ts'] for e in (l,s))>p['due'] and t-p['due']>=900:
            trade=dict(p,**mtm,closed=t)
            x['trades'].insert(0,trade)
            del x['trades'][50:]
            x['count']+=1
            x['wins']+=int(mtm['net']>0)
            x['net']+=mtm['net']
            x['fees']+=mtm['fee']
            x['slip']+=mtm['slip']
            x['position']=None
        elif not p.get('exit'):
            mids=[sum(float(pair[e][side][0][0]) for side in ('asks','bids'))/2 for e in (l,s)]
            spread=20000*(mids[1]-mids[0])/sum(mids)
            reason=('组合止损' if mtm['net']<=-.01*p['buy']*p['qty'] else
                    '超时' if t-p['opened']>=1800000 else
                    '结算保护' if min(pair[e]['ft'] for e in (l,s))-t<30000 else
                    '价差回归' if spread<=p['mean']+.5*p['sd'] else '')
            if reason:
                p.update(exit=reason,due=t)
    elif order:
        if t-order['signal']<900:
            return rows
        match=next((r for r in rows if route(r)==route(order) and r['status']=='通过'),None)
        if (match and t-order['signal']<=2500 and
            min(f['rows'][match['coin']][e]['ts'] for e in route(match)[1:])>order['signal']):
            group=f['rows'][match['coin']]
            specs={e:{k:group[e][k] for k in ('symbol','step','mn','mx','unit','floor')} for e in route(match)[1:]}
            x['position']=dict(match,opened=t,signal=order['signal'],specs=specs,mark=mark(match,group))
            remember(x,order,'已模拟开仓')
        else:
            x['skipped']+=1
            check=next((r for r in rows if route(r)==route(order)),None)
            reason=('延迟超时' if t-order['signal']>2500 else '盘口或方向变化' if not check
                    else '报价未更新' if match else check['status'])
            remember(x,order,'放弃 · '+reason)
        x['pending']=None
    else:
        signal=next((r for r in rows if r['status']=='通过'),None)
        if signal:
            x['signals']+=1
            x['pending']=dict(signal,signal=t)
    return rows

def restore(db):
    db.execute('CREATE TABLE IF NOT EXISTS hourly(t INTEGER PRIMARY KEY, data BLOB)')
    db.execute('CREATE TABLE IF NOT EXISTS batches(t INTEGER PRIMARY KEY, payload BLOB)')
    db.execute('CREATE TABLE IF NOT EXISTS ledger(id INTEGER PRIMARY KEY, data BLOB)')
    row=db.execute('SELECT data FROM ledger WHERE id=1').fetchone()
    return unpack(row[0]) if row else empty()


def pack(data):
    return zlib.compress(json.dumps(data,allow_nan=False,separators=(',',':')).encode(),3)


def unpack(blob):
    return json.loads(zlib.decompress(blob))


def flush(db, initial, batch, x, hours=None):
    with db:
        t=batch[-1]['t']
        if '_saved_trades' not in initial:
            ledger(db,'A10',dict(initial),'trades','count')
            for event in initial['events']:
                record(db,'A10','review',event['signal'],event)
        ledger(db,'A10',x,'trades','count')
        for event in x['events']:
            if event.get('resolved',0)<=initial['last'] and initial.get('_saved_trades') is not None:
                break
            record(db,'A10','review',event['signal'],event)
        db.execute('INSERT INTO batches VALUES(?,?)',(t,pack([initial,batch])))
        db.execute('INSERT OR REPLACE INTO ledger VALUES(1,?)',(pack(x),))
        if hours:
            for stamp in {f['t']//stats.HOUR*stats.HOUR for f in batch}:
                db.execute('INSERT OR REPLACE INTO hourly VALUES(?,?)',(stamp,pack(hours[stamp])))


def replay(path):
    hours={}
    with closing(sqlite3.connect(Path(path).resolve().as_uri()+'?mode=ro',uri=True)) as db:
        x=None
        total=0
        for payload, in db.execute('SELECT payload FROM batches ORDER BY t'):
            initial,batch=unpack(payload)
            if x is None:
                x=initial
                before={k:x[k] for k in ('count','signals','skipped','net','fees','slip','wins')}
            for f in batch:
                stats.observe(hours,x,advance(x,f))
                total+=1
        if not total:
            return {'frames':0}
        return dict(frames=total,**{k:x[k]-v for k,v in before.items()},position=x['position'],
                    research=stats.summary(hours))


def snapshot(x,rows,t,selected,books,source):
    return dict(at=t, selected=list(selected), universe=sum(len(g)>1 for g in source[1].values()),
                source=source[0],rows=rows,
                feeds={e:sum(k.startswith(e+':') and 0<=t-v['ts']<=1500 for k,v in books.items()) for e in VENUES},
                **{k:v for k,v in x.items() if k!='hist'})


async def run():
    global LATEST
    selected,books,tasks = {},{},{}
    refresh=0
    with closing(sqlite3.connect(DB)) as db:
        x=restore(db)
        observer=Tracker('A10')
        observer.restore(db)
        hours={t:unpack(blob) for t,blob in db.execute('SELECT t,data FROM hourly ORDER BY t DESC LIMIT 72')}
        initial=unpack(pack(x))
        batch=[]
        try:
            while True:
                t=ms()
                source=arb_radar.PUBLIC_PAIRS
                held=x['position'] or x['pending']
                if source[1] and t>=refresh and t-source[0]<60000:
                    target=select(source[1],held)
                    if held and 'specs' in held:
                        target[held['coin']]=held['specs']
                    for e in VENUES:
                        symbols=sorted(g[e]['symbol'] for g in target.values() if e in g)
                        if held and e in tasks:
                            continue
                        if e in tasks and tasks[e][0]==symbols:
                            continue
                        if e in tasks:
                            task=tasks.pop(e)[1]
                            task.cancel()
                            await asyncio.gather(task,return_exceptions=True)
                        if symbols:
                            tasks[e]=(symbols,asyncio.create_task(stream(e,symbols,books)))
                    if not held or not selected:
                        selected=target
                    refresh=t+(5000 if held else 300000)
                t=ms()
                f=frame(t,selected,books,source)
                rows=advance(x,f)
                stats.observe(hours,x,rows)
                while min(hours)<(t//stats.HOUR-71)*stats.HOUR:
                    del hours[min(hours)]
                batch.append(f)
                observation=observer.update(t,rows,f['rows'],signal=x['pending'],
                                            event=x['events'][0] if x['events'] else None)
                observer.save(db,force=bool(x['pending']))
                LATEST=dict(snapshot(x,rows,t,selected,books,source),research=stats.summary(hours),
                            observation=observation)
                if (len(batch)>=30 or x['signals']!=initial['signals'] or x['skipped']!=initial['skipped']
                        or bool(x['position'])!=bool(initial['position'])):
                    flush(db,initial,batch,x,hours)
                    initial=unpack(pack(x))
                    batch=[]
                await asyncio.sleep(1)
        finally:
            observer.save(db,force=True)
            for _,task in tasks.values():
                task.cancel()
            await asyncio.gather(*(task for _,task in tasks.values()),return_exceptions=True)
            if batch and x['last']==batch[-1]['t']:
                flush(db,initial,batch,x,hours)


async def worker():
    global LATEST
    while True:
        try:
            await run()
        except Exception:
            logging.exception('A10 paper worker')
            LATEST={'at':0,'error':'模拟暂停，请检查存储与后端日志'}
            await asyncio.sleep(15)


@router.get('/spread')
def status(response:Response):
    response.headers['Cache-Control']='no-store'
    return LATEST


if __name__=='__main__':
    print(json.dumps(replay(DB),ensure_ascii=False,indent=2))

