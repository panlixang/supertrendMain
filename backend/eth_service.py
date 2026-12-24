"""Public market data and durable simulated fills. No exchange account dependencies."""
import asyncio
import json
import logging
import math
import sqlite3
import time
import urllib.request
from contextlib import closing
from pathlib import Path

from eth_strategy import H, VERSION, advance, book, fill, signal

DB = Path(__file__).with_name('eth-paper.sqlite3')
logger = logging.getLogger(__name__)


def now_ms():
    return int(time.time()*1000)


def public(path):
    url = 'https://fapi.binance.com/fapi/v1/' + path
    req = urllib.request.Request(url, headers={'User-Agent': 'ETH-paper/1.0'})
    with urllib.request.urlopen(req, timeout=8) as response:
        return json.load(response)


def market(cache):
    hour = now_ms()//H*H
    warm = not cache or hour-cache[-1][0] > 70*H
    merged = {} if warm else {r[0]:list(r) for r in cache}
    before = ''
    for _ in range(3 if warm else 1):
        page = public('klines?symbol=ETHUSDT&interval=1h&limit='+('1000' if warm else '80')+before)
        for r in page:
            merged[r[0]] = [r[0], *map(float, r[1:6]), 0.]
        before = '&endTime='+str(page[0][0]-1)
    rates = public('fundingRate?symbol=ETHUSDT&limit=100')
    times = []
    for r in rates:
        t = round(r['fundingTime']/H)*H
        times.append(t)
        if t in merged:
            merged[t][6] = float(r['fundingRate'])
    if not times or hour-times[-1] >= 8*H or any(y-x>8*H for x,y in zip(times,times[1:])):
        raise ValueError('等待完整资金费率')
    rows = sorted(merged.values())[-2500:]
    if len(rows)<2401 or rows[-1][0]!=hour:
        raise ValueError('小时行情缺失或过期')
    for i,(t,o,h,l,c,v,f) in enumerate(rows):
        if (t%H or (i and t-rows[i-1][0]!=H) or not all(map(math.isfinite,(o,h,l,c,v,f)))
                or l<=0 or min(o,c)<l or max(o,c)>h or v<0):
            raise ValueError('行情不连续或异常')
    q = public('ticker/bookTicker?symbol=ETHUSDT')
    bid,ask = float(q['bidPrice']),float(q['askPrice'])
    stamp = int(q['time'])
    if not (0 < bid <= ask < math.inf and hour <= stamp < hour+H and abs(now_ms()-stamp)<15000):
        raise ValueError('买卖盘报价过期')
    return rows, dict(at=stamp,hour=hour,bid=bid,ask=ask,price=(bid+ask)/2,firstRate=times[0])


def initial(amount=10000):
    return dict(initial=amount,enabled=False,last=0,signal=None,tick=None,model=VERSION,
                actual=book(amount),theory=book(amount),error='',missed=0,audit=[],revision=0)


def apply(a, rows, quote):
    t = quote['hour']
    if a['model'] != VERSION:
        raise ValueError('模型版本已变更，请核对原账户')
    if a['tick'] and quote['at'] < a['tick']['at']:
        return
    if t < a['last']:
        raise ValueError('账户进度领先于行情')
    a.update(tick=quote,error='')
    if a['last']==t:
        return
    active = a['enabled'] or any(a[k]['position'] for k in ('actual','theory'))
    count = (t-a['last'])//H if active and a['last'] else 1
    if count>720 or count>len(rows)-1224:
        raise ValueError('数据缺口超过恢复范围，暂停自动撮合')
    if active and quote.get('firstRate',0)>a['last']+H:
        raise ValueError('历史资金费不足，停止补算')
    for i in range(len(rows)-count,len(rows)):
        row = rows[i]
        s = signal(rows,i)
        a.update(last=row[0],signal=s)
        if not active:
            continue
        timely = row[0]==t and quote['at']-t<120000
        eligible = a['enabled'] and s['ok'] and not a['actual']['position']
        advance(a['theory'],s,row,a['enabled'])
        advance(a['actual'],s,row,a['enabled'] and timely,quote)
        if eligible and not timely:
            a['missed'] += 1
        if s['ok'] or not timely or a['actual']['position'] or a['theory']['position']:
            a['audit'].insert(0,dict(**s,opening=row[1],late=not timely,
                missed=eligible and not timely,actual=bool(a['actual']['position']),
                theory=bool(a['theory']['position']),model=VERSION))
    a['revision'] += 1


def transaction(change=None, db=DB):
    # Serialize updates across web workers. Both books and cursor commit together.
    with closing(sqlite3.connect(db,timeout=8)) as conn:
        conn.execute('CREATE TABLE IF NOT EXISTS account(id INTEGER PRIMARY KEY, data TEXT NOT NULL)')
        conn.execute('BEGIN IMMEDIATE')
        row = conn.execute('SELECT data FROM account WHERE id=1').fetchone()
        a = json.loads(row[0]) if row else initial()
        if change:
            change(a)
            conn.execute('INSERT OR REPLACE INTO account VALUES(1,?)',
                         (json.dumps(a,allow_nan=False,ensure_ascii=False),))
        conn.commit()
        return a


def control(a, action, revision, amount=None):
    if revision != a['revision']:
        raise ValueError('账户已更新，请刷新后重试')
    if action=='stop':
        a['enabled']=False
    elif action=='reset':
        if a['enabled'] or a['actual']['position'] or a['theory']['position']:
            raise ValueError('请先停止并平仓')
        if amount is None or not 10<=amount<=1e9:
            raise ValueError('资金应为 10 至 10 亿 USDT')
        a.update(initial(amount))
    else:
        tick=a['tick']
        if (not tick or a['error'] or abs(now_ms()-tick['at'])>45000
                or now_ms()//H*H!=a['last'] or a['model']!=VERSION):
            raise ValueError('请等待新鲜行情')
        if action=='start':
            a['enabled']=True
        elif action=='flat':
            a['enabled']=False
            for key,price in [('actual',tick['bid']),('theory',tick['price'])]:
                if a[key]['position']:
                    fill(a[key],{'time':tick['at']},price,tick['at'],'手动模拟平仓',tick['price'])
        else:
            raise ValueError('未知操作')
    a['revision']=revision+1


async def worker():
    cache=[]
    while True:
        try:
            cache,q=await asyncio.to_thread(market,cache)
            await asyncio.to_thread(transaction,lambda a:apply(a,cache,q))
        except Exception as exc:
            logger.warning('ETH paper paused: %s',exc)
            msg=str(exc) if isinstance(exc,ValueError) else '公开行情或本地存储异常，后台重试中'
            try:
                await asyncio.to_thread(transaction,lambda a:a.update(error=msg))
            except Exception:
                logger.exception('ETH paper storage unavailable')
        await asyncio.sleep(8 if now_ms()%H<120000 else min(30,(H-now_ms()%H)/1000+1))
