"""K-line strategy execution. Single service process. Secrets only in RAM."""
import asyncio
import hashlib
import logging
import json
import math
import os
import secrets
import sqlite3
import threading
from contextlib import closing
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import APIRouter, Request, HTTPException, Response
import creds
import v6_paper
import wave_paper
import wave_strategy
import v14_strategy
from eth_service import now_ms, public
from structure_venue import Venue, Halt, check, number
from strategy_archive import execution

router = APIRouter(prefix='/api/structure')
ROOT = Path(__file__).resolve().parent
DB = ROOT / 'structure-exchange.sqlite3'
COINS = {'v14':'ETH','wave':'BTC'}
LOCK = threading.RLock()
KEYS = {}
ARMED = set()
CACHE = {}
CHECKED = {}


def authorize(request, *, allow_http=False):
    host = request.url.hostname
    origin = request.headers.get('origin')
    if (request.headers.get('sec-fetch-site') not in (None,'same-origin') or
            (origin and urlsplit(origin).netloc.lower()!=request.headers.get('host','').lower())):
        raise HTTPException(403,'请使用同源页面')
    token = os.environ.get('STRUCTURE_ADMIN_TOKEN','')
    local = (host in ('localhost','127.0.0.1','::1') and request.client and
             request.client.host in ('127.0.0.1','::1') and
             not any(k in request.headers for k in ('forwarded','x-forwarded-for','x-real-ip')))
    if not local and request.url.scheme!='https' and not allow_http:
        raise HTTPException(403,'远程管理需要 HTTPS')
    if token:
        if len(token)<16 or not secrets.compare_digest(token.encode(),request.headers.get('x-structure-token','').encode()):
            raise HTTPException(403,'请填写服务端配置的管理口令（至少16位）')
        return
    if not local:
        raise HTTPException(403,'远程管理请先在服务端设置 STRUCTURE_ADMIN_TOKEN')


def read():
    if not DB.exists():
        return {}
    with closing(sqlite3.connect(DB)) as db:
        row = db.execute('SELECT data FROM execution WHERE id=1').fetchone()
    return json.loads(row[0]) if row else {}


def save(state):
    with closing(sqlite3.connect(DB)) as db, db:
        db.execute('CREATE TABLE IF NOT EXISTS execution (id INTEGER PRIMARY KEY,data TEXT NOT NULL)')
        row = db.execute('SELECT data FROM execution WHERE id=1').fetchone()
        prior = json.loads(row[0]) if row else {}
        for name, account in state.items():
            execution(db, name, prior.get(name), account)
            if account.get('engine'):
                del account['engine']['audit'][192:]
        db.execute('INSERT OR REPLACE INTO execution VALUES(1,?)',(json.dumps(state,allow_nan=False),))


def fresh():
    return dict(enabled=False,cap=0,position=None,pending=None,error='',orders=[],engine=None)


def client(data, name):
    key = KEYS.get(name)
    check(key is not None,'请先验证 API 凭据')
    check(data['fingerprint']==fingerprint(key),'凭据已变更')
    return Venue(key,COINS[name])


def fingerprint(key):
    return hashlib.sha256(json.dumps([key.exchange,key.paper,key.api_key]).encode()).hexdigest()


def view(state):
    result = {}
    for name in COINS:
        x = state.get(name,fresh())
        engine = x.get('engine') or {}
        result[name] = {k:v for k,v in x.items() if k not in ('engine','fingerprint')}
        result[name].update(connected=name in KEYS,armed=name in ARMED,enabled=name in ARMED and x['enabled'],
                            tick=engine.get('tick'),signal=engine.get('signal'),last=engine.get('last'))
    return result


def verify(venue,x):
    qty = venue.position()
    p = x['position']
    check(qty==(number(p['size'])*p['d'] if p else 0),
          '交易所与本页持仓不一致，可能已触发止损。请核对仓位及挂单')


def settle(state,name,venue):
    x = state[name]
    intent = x['pending']
    fill = venue.confirm(intent)
    fill.update(exchange=x['exchange'],paper=x['paper'],reason=intent['reason'])
    x['orders'].insert(0,fill)
    del x['orders'][500:]
    x['position'] = None if intent['closing'] else dict(intent,entry=fill['price'],qty=fill['qty'],time=fill['time'])
    x['pending']=None
    save(state)


def execute(state,name,venue,reason,p=None):
    x=state[name]
    check(not x['pending'],'存在未确认委托')
    verify(venue,x)
    if p:
        check(not x['position'] and x['enabled'] and name in ARMED,'未启用或已有仓位')
        x['balance']=venue.account()
        check(x['balance']['available']>=x['cap'],'可用 USDT 低于本策略预算')
        intent=venue.plan(p,x['cap'])
        check(0<=now_ms()-p['time']<120000,'开仓信号已过期')
    else:
        check(x['position'],'没有本策略持仓')
        intent={k:x['position'][k] for k in ('size','unit','d')}
    intent.update(client='KS'+secrets.token_hex(13),closing=not p,reason=reason)
    x['pending']=intent
    save(state)
    intent['id']=venue.send(intent)
    save(state)
    settle(state,name,venue)


def pause(state,name,exc):
    x=state[name]
    x.update(enabled=False,error=str(exc) if isinstance(exc,Halt) else '行情、交易所响应或策略异常，请核对交易所')
    ARMED.discard(name)
    save(state)


def command(state,b):
    name=b.get('name')
    check(name in COINS,'策略无效')
    x=state.setdefault(name,fresh())
    action=b.get('action')
    if action=='connect':
        check(name not in ARMED,'请先停止策略')
        check(b.get('exchange') in ('okx','bitget') and type(b.get('paper')) is bool,'环境无效')
        values=[b.get(k) for k in ('api_key','api_secret','passphrase')]
        check(all(isinstance(v,str) and 0<len(v.strip())<=256 for v in values),'请完整填写三项凭据')
        key=creds.Creds(b['exchange'],*[v.strip() for v in values],paper=b['paper'],label='structure')
        changed=x.get('fingerprint')!=fingerprint(key)
        check(not changed or not (x['pending'] or x['position']),'持仓或委托未清，请重连原账户')
        venue=Venue(key,COINS[name])
        balance=venue.account()
        if changed:
            x=state[name]=fresh()
        x.update(exchange=key.exchange,paper=key.paper,hint=key.masked_key,
                 fingerprint=fingerprint(key),balance=balance,enabled=False,session=secrets.token_hex(10))
        KEYS[name]=key
        save(state)
        return
    check(x.get('session') and b.get('exchange')==x.get('exchange') and b.get('paper') is x.get('paper')
          and b.get('session')==x.get('session'),'账户已变化，请刷新')
    if action=='stop':
        x['enabled']=False
        if not x['position']:
            ARMED.discard(name)
    elif action=='disconnect':
        check(not (name in ARMED or x['position'] or x['pending']),'请先停止并处理委托与持仓')
        KEYS.pop(name,None)
        x['enabled']=False
    else:
        venue=client(x,name)
        if action in ('start','flat'):
            check(b.get('confirm')==('模拟' if x['paper'] else '实盘')+COINS[name],'请确认账户和品种')
        if action=='ping':
            x['balance']=venue.account()
        elif action=='review':
            check(name not in ARMED,'请先停止')
            if x['pending']:
                settle(state,name,venue)
            verify(venue,x)
            x['error']=''
        elif action=='clear':
            check(name not in ARMED and b.get('confirm')=='已核对空仓'+COINS[name],'请先在交易所核对')
            check(not venue.position(),'交易所尚未空仓')
            x.update(enabled=False,position=None,pending=None,engine=None,error='')
        elif action=='flat':
            x['enabled']=False
            ARMED.discard(name)
            try:
                execute(state,name,venue,'手动平仓')
                x.update(engine=None,error='')
            except Exception as exc:
                pause(state,name,exc)
                raise
        elif action=='start':
            check(name not in ARMED and not x['pending'],'已运行或尚有待核对订单')
            cap=float(b.get('cap',0))
            check(math.isfinite(cap) and 10<=cap<=1000000,'预算范围 10 至 1000000 USDT')
            verify(venue,x)
            x['balance']=venue.account()
            if x['position']:
                check(x['engine'] and x['engine']['actual']['position'] and cap==x['cap'],'恢复管理须使用原预算和策略状态')
            else:
                check(cap<=x['balance']['available'],'可用 USDT 不足')
                x['engine']=(wave_strategy if name=='wave' else v14_strategy).initial(cap)
            x.update(enabled=True,cap=cap,error='',started=now_ms(),session=secrets.token_hex(10))
            x['engine']['enabled']=True
            save(state)
            ARMED.add(name)
            return
        else:
            raise Halt('未知操作')
    save(state)


@router.get('/account')
def status(request:Request,response:Response):
    authorize(request,allow_http=True)
    response.headers['Cache-Control']='no-store'
    with LOCK:
        return view(read())


@router.post('/account')
async def update(request:Request):
    authorize(request,allow_http=True)
    if request.headers.get('content-type','').split(';')[0]!='application/json':
        raise HTTPException(415,'请求格式错误')
    b=await request.json()
    if not isinstance(b,dict):
        raise HTTPException(400,'请求格式错误')
    def change():
        with LOCK:
            state=read()
            try:
                command(state,b)
                return view(state)
            except Halt as exc:
                raise HTTPException(409,str(exc)) from None
            except Exception:
                raise HTTPException(409,'操作未确认，请核对交易所账户及委托') from None
    return await asyncio.to_thread(change)


@router.get('/candles')
def candles(symbol:str,interval:str='15m',end:int=0):
    if symbol not in ('BTCUSDT','ETHUSDT') or interval not in ('5m','15m','1h','4h','1d') or end<0:
        raise HTTPException(400,'不支持的品种或周期')
    try:
        rows=public(f'klines?symbol={symbol}&interval={interval}&limit=500'+(f'&endTime={end}' if end else ''))
        return [dict(time=int(r[0])//1000,open=float(r[1]),high=float(r[2]),low=float(r[3]),close=float(r[4])) for r in rows]
    except Exception:
        raise HTTPException(502,'币安永续 K 线获取失败') from None


def step(name):
    if name not in ARMED:
        return
    try:
        cached=CACHE.get(name,[])
        if name=='wave':
            if not cached or cached[-1][0]!=now_ms()//wave_strategy.STEP*wave_strategy.STEP:
                CACHE[name],q,first=wave_paper.fetch(cached)
            else:
                q,first=wave_paper.quote(),cached[0][0]
            args=(CACHE[name],q,first)
        else:
            if not cached or cached[1][-1][0]!=now_ms()//v6_paper.Q*v6_paper.Q:
                hours,rows,q=v6_paper.fetch(cached[0] if cached else [])
                CACHE[name]=(hours,rows)
            else:
                q=v6_paper.quote()
                q['firstRate']=cached[0][0][0]
            args=(*CACHE[name],q,v14_strategy)
    except Exception:
        with LOCK:
            if name in ARMED:
                state=read()
                state[name]['error']='行情不可用，等待恢复；请关注交易所持仓'
                save(state)
        return
    with LOCK:
        if name not in ARMED:
            return
        state=read()
        x=state[name]
        try:
            venue=client(x,name)
            engine=x['engine']
            step_ms=wave_strategy.STEP if name=='wave' else v6_paper.Q
            engine['enabled']=x['enabled'] and q['at']//step_ms*step_ms>=x['started']
            book=engine['actual']
            before=len(book['orders'])
            if name=='wave':
                wave_paper.apply(engine,*args)
            else:
                v6_paper.apply(engine,*args)
            x['error']=''
            p=book['position']
            if x['position'] and (not p or len(book['orders'])!=before):
                reason=next((r['reason'] for r in book['orders'][:len(book['orders'])-before] if r['side'].startswith('平')),'策略退出')
                execute(state,name,venue,reason)
            if p and not x['position']:
                check(p['time']>=x['started'],'跳过启动前信号，请重新启动')
                execute(state,name,venue,book['orders'][0]['reason'],p)
                CHECKED[name]=now_ms()
            if x['position'] and now_ms()-CHECKED.get(name,0)>60000:
                verify(venue,x)
                CHECKED[name]=now_ms()
            if not x['enabled'] and not x['position']:
                ARMED.discard(name)
            for k in ('actual','theory'):
                del engine[k]['orders'][100:]
            save(state)
        except Exception as exc:
            pause(state,name,exc)


async def worker():
    while True:
        for name in COINS:
            try:
                await asyncio.to_thread(step,name)
            except Exception:
                ARMED.discard(name)
                logging.error('K structure storage/worker failure, halted %s',name)
        await asyncio.sleep(5)
