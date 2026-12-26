"""Isolated SQLite paper account, public market data only."""
import asyncio
import json
import logging
import math
import sqlite3
from contextlib import closing, asynccontextmanager
from pathlib import Path
from fastapi import APIRouter, FastAPI, Response, Request, HTTPException
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from eth_api import Command
from strategy_archive import change_account
from eth_service import public, market, now_ms
from v6_strategy import H, Q, VERSION, initial, evaluate, advance, fill, short_tick

DB = Path(__file__).with_name('eth-v6-paper.sqlite3')
router = APIRouter(prefix='/api/eth-v6-paper',tags=['ETH V6 paper'])
logger = logging.getLogger(__name__)


def transaction(change=None, db=DB, factory=initial):
    with closing(sqlite3.connect(db, timeout=10)) as conn:
        conn.execute('CREATE TABLE IF NOT EXISTS account(id INTEGER PRIMARY KEY, data TEXT NOT NULL)')
        conn.execute('BEGIN IMMEDIATE')
        row = conn.execute('SELECT data FROM account WHERE id=1').fetchone()
        a = json.loads(row[0]) if row else factory()
        if change:
            change_account(conn, a, change)
            conn.execute('INSERT OR REPLACE INTO account VALUES(1,?)',
                         (json.dumps(a,allow_nan=False,ensure_ascii=False),))
        conn.commit()
        return a


def quote():
    r = public('ticker/bookTicker?symbol=ETHUSDT')
    at = int(r['time'])
    bid,ask = float(r['bidPrice']),float(r['askPrice'])
    if not 0<bid<=ask<math.inf or abs(now_ms()-at)>15000 or at//Q != now_ms()//Q:
        raise ValueError('盘口过期，等待新报价')
    return dict(at=at,bid=bid,ask=ask,price=(bid+ask)/2)


def fetch(cache):
    hours,q = market(cache)
    raw = public('klines?symbol=ETHUSDT&interval=15m&limit=1000')
    rows = [[int(r[0]),*map(float,r[1:6]),0.] for r in raw]
    rates = {r[0]:r[6] for r in hours}
    for i,r in enumerate(rows):
        t,o,h,l,c,v,_ = r
        if (t%Q or (i and t-rows[i-1][0]!=Q) or not all(map(math.isfinite,r))
                or not 0<l<=min(o,c)<=max(o,c)<=h or v<0):
            raise ValueError('15 分钟行情不连续或异常')
        r[6] = rates.get(t,0.)
    live = quote()
    if (len(rows)<341 or rows[-1][0]!=live['at']//Q*Q or
            hours[-1][0]!=live['at']//H*H):
        raise ValueError('行情尚未切换至新周期')
    live['firstRate'] = q['firstRate']
    return hours,rows,live


def apply(a,hours,rows,q,strategy=None):
    version = strategy.VERSION if strategy else VERSION
    on_tick = strategy.short_tick if strategy else short_tick
    on_bar = strategy.advance if strategy else advance
    analyze = strategy.evaluate if strategy else evaluate
    if a['model']!=version:
        raise ValueError('模型版本变更，已暂停，请核对账户')
    if a['tick'] and q['at']<a['tick']['at']:
        return
    t = q['at']//Q*Q
    if a['last']>t:
        raise ValueError('账户时间领先于行情')
    a.update(tick=q,error='')
    if a['last']==t:
        n = len(a['actual']['orders'])
        on_tick(a['actual'],q)
        if len(a['actual']['orders'])!=n:
            a['revision'] += 1
        return
    active = a['enabled'] or any(a[k]['position'] for k in ('actual','theory'))
    count = (t-a['last'])//Q if active and a['last'] else 1
    if count>len(rows)-340 or (active and a['last'] and q['firstRate']>a['last']+Q):
        raise ValueError('行情缺口过长，暂停补算，请核对持仓')
    for j in range(len(rows)-count,len(rows)):
        row = rows[j]
        i = (row[0]-hours[0][0])//H
        s = analyze(hours,i,rows,j)
        current = row[0]==t
        timely = current and q['at']-t<120000
        if active:
            pending = a['actual'].get('wait')
            if pending:
                s['confirmed'] = pending['d']*(rows[j-1][4]-pending['edge'])>0
            on_bar(a['theory'],s,row,rows[j-1],a['enabled'])
            on_bar(a['actual'],s,row,rows[j-1],a['enabled'] and timely,q,current)
            if not timely and a['enabled'] and (s['long'] or s['short'] or s.get('extra') or s.get('confirmed')):
                a['missed'] += 1
        a.update(last=row[0],signal=s)
        a['audit'].insert(0,dict(**s,late=not timely,enabled=a['enabled']))
    on_tick(a['actual'],q)
    a['revision'] += 1


def control(a, action, revision, amount=None, strategy=None):
    version = strategy.VERSION if strategy else VERSION
    factory = strategy.initial if strategy else initial
    if revision!=a['revision']:
        raise ValueError('账户已更新，请刷新后重试')
    if action=='stop':
        a['enabled']=False
    elif action=='reset':
        if a['enabled'] or a['actual']['position'] or a['theory']['position']:
            raise ValueError('请先暂停并平仓')
        if amount is None or not 10<=amount<=1e9:
            raise ValueError('资金应为 10 至 10 亿 USDT')
        a.update(factory(amount))
    else:
        q = a['tick']
        if (not q or a['error'] or abs(now_ms()-q['at'])>45000 or
                now_ms()//Q*Q!=a['last'] or a['model']!=version):
            raise ValueError('等待有效行情')
        if action=='start':
            a['enabled']=True
        elif action=='flat':
            a['enabled']=False
            for k in ('actual','theory'):
                if a[k]['position']:
                    fill(a[k],q['at'],q['price'],q['price'],'手动模拟平仓',
                         q if k=='actual' else None)
        else:
            raise ValueError('无效操作')
    if not a['enabled']:
        for k in ('actual','theory'):
            a[k].pop('wait',None)
    a['revision']=revision+1


@router.get('')
def status(response: Response):
    response.headers['Cache-Control']='no-store'
    return transaction()


@router.post('')
def update(body: Command, request: Request):
    if request.headers.get('sec-fetch-site')=='cross-site':
        raise HTTPException(403,'请使用同源页面')
    try:
        return transaction(lambda a:control(a,body.action,body.revision,body.amount))
    except ValueError as exc:
        raise HTTPException(409,str(exc)) from exc


async def worker(accounts=None):
    # A single public price stream serves independent paper ledgers.
    accounts = accounts or [(transaction,None)]
    cache=[]
    stamp=0
    while True:
        try:
            if stamp!=now_ms()//Q:
                cache,rows,q=await asyncio.to_thread(fetch,cache)
            else:
                q=await asyncio.to_thread(quote)
                if stamp!=q['at']//Q:
                    continue
            for store, strategy in accounts:
                try:
                    await asyncio.to_thread(store,lambda a:apply(a,cache,rows,q,strategy))
                except Exception as exc:
                    await report_error(store,exc)
            stamp=q['at']//Q
        except Exception as exc:
            stamp=0
            for store, _ in accounts:
                await report_error(store,exc)
        await asyncio.sleep(min(10,(Q-now_ms()%Q)/1000+1))


async def report_error(store,exc):
    logger.warning('Paper paused %s: %s',store,exc)
    msg=str(exc) if isinstance(exc,ValueError) else '公开行情或数据库异常，后台重试中'
    try:
        await asyncio.to_thread(store,lambda a:a.update(error=msg))
    except Exception:
        logger.exception('Paper storage unavailable')


@asynccontextmanager
async def lifespan(app):
    task=asyncio.create_task(worker())
    try:
        yield
    finally:
        task.cancel()
        await asyncio.gather(task,return_exceptions=True)


# Paper-only local entry point. Never import main or exchange execution modules.
app=FastAPI(lifespan=lifespan)
app.include_router(router)
dist=Path(__file__).resolve().parent.parent/'frontend/dist'
if (dist/'assets').is_dir():
    app.mount('/assets',StaticFiles(directory=dist/'assets'))
    @app.get('/k-structure')
    @app.get('/')
    def page():
        html=(dist/'index.html').read_text(encoding='utf-8')
        return HTMLResponse(html.replace('<body>', '<body data-v6-only="true">'),
                            headers={'Cache-Control':'no-cache'})

