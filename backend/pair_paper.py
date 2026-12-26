"""A1/A2 read-only local simulation. Public quotes only, independent ledgers."""
import asyncio
import json
import logging
import sqlite3
from strategy_archive import ledger, record
from contextlib import closing
from pathlib import Path

from fastapi import APIRouter, Response
from arb_market import HOST, STEPS, settings, scan, now_ms

DB = Path(__file__).with_name('pair-paper.sqlite3')
router = APIRouter(prefix='/api/arb')
BOOKS = {}
PRESETS = [('A1', settings('A1', dict(exchange=e, period=p))) for e in HOST for p in STEPS]
PRESETS += [('A2', settings('A2', dict(coin=c))) for c in ('BTC','ETH')]


def key(n,c):
    return n+'-'+(c['exchange']+'-'+c['period'] if n=='A1' else c['coin'])


def fresh(n,c,t):
    return dict(name=n,config=c,started=t,used=0,position=None,mark=None,signal=None,
                error='',count=0,wins=0,net=0.,missing=0,trades=[])


def price(q,d):
    return q['ask'] if d>0 else q['bid']


def enter(x,s):
    cap=x['config']['cap']
    pair=x['name']=='A1'
    d=s['direction']
    prices=[price(q,d*(1-2*i)) for i,q in enumerate(s['quotes'])]
    if pair:
        budget=cap/(1+s['beta'])
        quantities=[budget/prices[0],budget*s['beta']/prices[1]]
    else:
        quantities=[cap/(2*max(prices))]*2
    legs=[dict(exchange=q['exchange'],coin=q['coin'],d=d*(1-2*i),
               entry=prices[i],qty=quantities[i]) for i,q in enumerate(s['quotes'])]
    x['position']=dict(legs=legs,opened=s['at'],settle=0 if pair else s['times'][0],
                       estimate=0.,estimateAt=0,funding=0.,missing=False,settled=False)
    x['used']=s['end'] if pair else s['times'][0]


def advance(x,s):
    pair=x['name']=='A1'
    c=x['config']
    t=s['at']
    if x['signal'] and t<=x['signal']['at']:
        return
    x.update(signal=s,error='')
    if not x['position']:
        if not s['direction']:
            return
        event=s['end'] if pair else s['times'][0]
        if not pair and (event!=s['times'][1] or not 60000<event-t<=1800000):
            return
        if event<=x['used'] or (pair and event<x['started']):
            return
        enter(x,s)

    p=x['position']
    legs=p['legs']
    if not pair and not p['settled']:
        if t<p['settle']:
            if s['times']==[p['settle']]*2:
                p['estimate']=-sum(l['d']*l['qty']*rate*(q['ask']+q['bid'])/2
                                   for l,rate,q in zip(legs,s['rates'],s['quotes']))
                p['estimateAt']=t
        else:
            p['settled']=True
            p['missing']=not p['estimateAt'] or p['settle']-p['estimateAt']>60000
            if not p['missing']:
                p['funding']=p['estimate']
    exits=[price(q,-l['d']) for l,q in zip(legs,s['quotes'])]
    gross=sum(l['qty']*l['d']*(v-l['entry']) for l,v in zip(legs,exits))
    turnover=sum(l['qty']*(v+l['entry']) for l,v in zip(legs,exits))
    fee=turnover*c['fee']/10000
    slip=turnover*c['slip']/10000
    net=gross+p['funding']-fee-slip
    x['mark']=dict(exits=exits,gross=gross,fee=fee,slip=slip,net=net)
    reason=''
    if net<=-c['cap']*c['loss']/100:
        reason='组合止损'
    elif pair:
        if abs(s['z'])>=3.5 or not .25<=s['beta']<=3:
            reason='价差或对冲系数异常'
        elif legs[0]['d']*s['z']>=-.3:
            reason='价差回归'
    elif t>=p['settle']+30000:
        reason='结算后退出'
    elif t<p['settle'] and (s['side']!=legs[0]['d'] or s['times']!=[p['settle']]*2 or not s['gross']):
        reason='费率反转或结算时间变化'
    if reason:
        x['trades'].insert(0,dict(p,**x['mark'],closed=t,reason=reason))
        del x['trades'][100:]
        x['count']+=1
        x['wins']+=int(net>0)
        x['missing']+=int(p['missing'])
        x['net']+=net
        x.update(position=None,mark=None)


def step(n,c):
    k=key(n,c)
    with closing(sqlite3.connect(DB,timeout=10)) as db,db:
        db.execute('CREATE TABLE IF NOT EXISTS books(k TEXT PRIMARY KEY, data TEXT)')
        row=db.execute('SELECT data FROM books WHERE k=?',(k,)).fetchone()
        x=json.loads(row[0]) if row else fresh(n,c,now_ms())
        try:
            s=scan(n,c)
        except Exception:
            x['error']='公开行情缺失或过期，暂停撮合，展示上次记录'
        else:
            if '_saved_trades' not in x and x['trades']:
                ledger(db,k,x,'trades','count')
            advance(x,s)
            record(db,k,'scan',s['at'],dict(signal=s,config=c,position=x['position'],mark=x['mark']))
        ledger(db,k,x,'trades','count')
        db.execute('INSERT OR REPLACE INTO books VALUES(?,?)',(k,json.dumps(x,allow_nan=False)))
    return x


async def loop(n,c):
    k=key(n,c)
    while True:
        try:
            BOOKS[k]=await asyncio.to_thread(step,n,c)
        except Exception:
            logging.exception('Local simulation failed %s',k)
            BOOKS[k]=dict(BOOKS.get(k,{}),error='本地模拟异常，请检查日志和数据库')
        await asyncio.sleep(15)


async def worker():
    async def stagger(i,n,c):
        await asyncio.sleep(i*1.5)
        await loop(n,c)
    await asyncio.gather(*(stagger(i,n,c) for i,(n,c) in enumerate(PRESETS)))


@router.get('/local')
def local(response:Response,name:str,exchange:str='okx',coin:str='BTC',period:str='15m'):
    response.headers['Cache-Control']='no-store'
    if name not in ('A1','A2'):
        return {}
    return BOOKS.get(key(name,dict(exchange=exchange,coin=coin,period=period)),{})

