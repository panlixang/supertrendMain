"""Independent BTC paper account using Binance public USD-M market data."""
import asyncio
import math
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request, Response

from eth_api import Command
from eth_service import public, now_ms
import v6_paper as shared
import wave_strategy as wave
import wave_monitor as monitor
from wave_strategy import STEP, Q, SYMBOL, VERSION

DB = Path(__file__).with_name('btc-tfm-v6a-paper.sqlite3')
router = APIRouter(prefix='/api/btc-wave-paper',tags=['BTC wave paper'])
BOOKS = ('actual','theory')


def transaction(change=None):
    return shared.transaction(change,DB,wave.initial)


def quote():
    x = public('ticker/bookTicker?symbol='+SYMBOL)
    at,bid,ask = int(x['time']),float(x['bidPrice']),float(x['askPrice'])
    now = now_ms()
    if (x['symbol']!=SYMBOL or not 0<bid<=ask<math.inf or
            abs(at-now)>15000 or at//STEP!=now//STEP):
        raise ValueError('BTC 盘口异常或已过期')
    return dict(at=at,bid=bid,ask=ask,price=(bid+ask)/2)


def fetch(cache):
    t = now_ms()//STEP*STEP
    warm = not cache or t-cache[-1][0]>70*STEP
    merged = {} if warm else {r[0]:r for r in cache}
    before = ''
    for _ in range(3 if warm else 1):
        page = public('klines?symbol='+SYMBOL+'&interval=5m&limit='+('1000' if warm else '80')+before)
        for x in page:
            merged[int(x[0])] = [int(x[0]),*map(float,x[1:5]),0.]
        before = '&endTime='+str(int(page[0][0])-1)
    rates = public('fundingRate?symbol='+SYMBOL+'&limit=100')
    times = []
    for x in rates:
        k = round(int(x['fundingTime'])/STEP)*STEP
        times.append(k)
        if x['symbol']!=SYMBOL:
            raise ValueError('资金费品种不符')
        if k in merged:
            merged[k] = [*merged[k][:5],float(x['fundingRate'])]
    if (not times or t-times[-1]>=96*STEP or
            any(not 0<y-x<=96*STEP for x,y in zip(times,times[1:]))):
        raise ValueError('等待 BTC 资金费率更新')
    rows = sorted(merged.values())[-3000:]
    q = quote()
    if len(rows)<2401 or rows[-1][0]!=t or t!=q['at']//STEP*STEP:
        raise ValueError('等待 BTC 新周期行情')
    for i,row in enumerate(rows):
        k,o,h,l,c,_ = row
        if (k%STEP or i and k-rows[i-1][0]!=STEP or not all(map(math.isfinite,row))
                or not 0<l<=min(o,c)<=max(o,c)<=h):
            raise ValueError('BTC 五分钟 K 线异常')
    return rows,q,times[0]


def apply(a,rows,q,first_rate):
    if a['model']!=VERSION or a['symbol']!=SYMBOL:
        raise ValueError('浪形账户版本或品种不符')
    if a['tick'] and q['at']<a['tick']['at']:
        return
    t = q['at']//STEP*STEP
    if t<a['last'] or rows[-1][0]!=t:
        raise ValueError('BTC 账户与行情周期不符')
    a.update(tick=q,error='')
    if t==a['last']:
        count = len(a['actual']['orders'])
        wave.tick(a['actual'],q)
        monitor.sample(a)
        if count!=len(a['actual']['orders']):
            a['revision']+=1
        return
    active = a['enabled'] or any(a[k]['position'] for k in BOOKS)
    count = (t-a['last'])//STEP if active and a['last'] else 1
    if count>len(rows)-2400 or rows[-count][0]<first_rate:
        raise ValueError('BTC 停机时间超过可补算范围，请核对账户')
    for i in range(len(rows)-count,len(rows)):
        row = rows[i]
        at = row[0]
        current = at==t
        timely = current and q['at']-t<120000
        s = None
        if at%Q==0:
            s = wave.evaluate(rows[i-2400:i],at)
            a['signal'] = s
            a['audit'].insert(0,dict(**s,enabled=a['enabled'],late=not timely))
            if a['enabled'] and not timely and (s['long'] or s['short']):
                a['missed']+=1
        if active:
            wave.advance(a['theory'],rows[i-1],row,s,a['enabled'])
            wave.advance(a['actual'],rows[i-1],row,s,a['enabled'] and timely,q,current)
        a['last'] = at
    del a['audit'][192:]
    wave.tick(a['actual'],q)
    monitor.sample(a)
    a['revision']+=1


def control(a,cmd):
    if cmd.action in ('start','flat'):
        if cmd.revision!=a['revision']:
            raise ValueError('账户已更新，请刷新后重试')
        q = a['tick']
        if (a['model']!=VERSION or not q or a['error'] or abs(now_ms()-q['at'])>45000
                or now_ms()//STEP*STEP!=a['last']):
            raise ValueError('等待有效 BTC 行情')
        if cmd.action=='start':
            a.update(enabled=True,revision=a['revision']+1)
            monitor.sample(a)
            return
        for key in BOOKS:
            if a[key]['position']:
                wave.close(a[key],q['at'],q['price'],'手动模拟平仓',q if key=='actual' else None)
        a.update(enabled=False,revision=a['revision']+1)
        monitor.sample(a)
        return
    shared.control(a,cmd.action,cmd.revision,cmd.amount,wave)
    if cmd.action=='reset':
        a.pop('observations',None)


@router.get('')
def status(response: Response):
    response.headers['Cache-Control']='no-store'
    return monitor.view(transaction())


@router.post('')
def update(body: Command,request: Request):
    if request.headers.get('sec-fetch-site')=='cross-site':
        raise HTTPException(403,'请使用同源页面')
    try:
        return monitor.view(transaction(lambda a:control(a,body)))
    except ValueError as exc:
        raise HTTPException(409,str(exc)) from exc


async def worker():
    rows = []
    while True:
        try:
            if not rows or rows[-1][0]!=now_ms()//STEP*STEP:
                rows,q,first_rate = await asyncio.to_thread(fetch,rows)
            else:
                q = await asyncio.to_thread(quote)
                if q['at']//STEP*STEP!=rows[-1][0]:
                    continue
            await asyncio.to_thread(transaction,lambda a:apply(a,rows,q,first_rate))
        except Exception as exc:
            await shared.report_error(transaction,exc)
        await asyncio.sleep(min(10,(STEP-now_ms()%STEP)/1000+1))

