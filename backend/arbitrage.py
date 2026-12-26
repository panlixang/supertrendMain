"""Single-process, independently armed two-leg execution."""
import asyncio
import json
import logging
import math
import secrets
import sqlite3
import threading
from contextlib import closing
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request, Response
import creds
from structure_exchange import authorize, fingerprint
from structure_venue import Venue, Halt, check, number, floor_step, D
from arb_market import settings, legs, scan, now_ms, parallel
from strategy_archive import execution

router=APIRouter(prefix='/api/arb')
DB=Path(__file__).with_name('arbitrage.sqlite3')
NAMES=('A1','A2','A5')
LOCK={n:threading.RLock() for n in NAMES}
KEYS={}
RUN=set()
CLAIMS={}
GUARD=threading.Lock()
PREVIEW={}
REFRESH=threading.Lock()


def read(n):
    if DB.exists():
        with closing(sqlite3.connect(DB)) as db:
            row=db.execute('SELECT data FROM books WHERE name=?',(n,)).fetchone()
        if row:
            return json.loads(row[0])
    return dict(name=n,enabled=False,position=[],orders=[],pending=[],error='',session='',paper=True)


def save(x):
    with closing(sqlite3.connect(DB)) as db,db:
        db.execute('CREATE TABLE IF NOT EXISTS books(name TEXT PRIMARY KEY,data TEXT)')
        row=db.execute('SELECT data FROM books WHERE name=?',(x['name'],)).fetchone()
        execution(db,x['name'],json.loads(row[0]) if row else None,x)
        db.execute('INSERT OR REPLACE INTO books VALUES(?,?)',(x['name'],json.dumps(x,allow_nan=False)))


def view(x):
    n=x['name']
    return dict({k:v for k,v in x.items() if k!='ids'},connected=n in KEYS,running=n in RUN)


def venues(x):
    keys=KEYS.get(x['name'])
    check(keys and x['ids']=={e:fingerprint(k) for e,k in keys.items()},'请重新连接原账户')
    return [Venue(keys[e],coin) for e,coin in legs(x['name'],x['config'])]


def verify(vs,pos,managed=None):
    actual=parallel(lambda v:v.position(),vs)
    if managed and pos and actual.count(0)==1:
        i=1 if actual[0]==0 else 0
        p=pos[i]
        if actual[i]==number(p['size'])*p['d']:
            # One exchange may have triggered its attached stop independently.
            order=dict(p,client='AR'+secrets.token_hex(13),closing=True,reason='另一腿已空仓')
            managed['pending']=[order]
            save(managed)
            order['id']=vs[i].send(order)
            f=vs[i].confirm(order)
            managed['orders'].insert(0,dict(f,coin=p['coin'],exchange=p['exchange'],client=order['client'],
                                             reason=order['reason'],paper=managed['paper']))
            managed.update(position=[],pending=[])
            managed.pop('mark',None)
            save(managed)
            raise Halt('一腿已空仓，另一腿已减仓成交。策略暂停，请核对两边账户及条件单')
    for i,q in enumerate(actual):
        check(q==(number(pos[i]['size'])*pos[i]['d'] if pos else 0),'仓位不一致，请立即核对双腿和保护单')


def balances(vs):
    return parallel(lambda v:v.account(),vs)


def reserve(x):
    n=x['name']
    def claims(y):
        if y['name']=='A5':
            return {(v,'*') for v in y['ids'].values()}
        return {(y['ids'][e],coin) for e,coin in legs(y['name'],y['config'])}
    ids=claims(x)
    with GUARD:
        for other in NAMES:
            if other==n:
                continue
            y=read(other)
            used=CLAIMS.get(other,set())
            if y['position'] or y['pending']:
                used=used|claims(y)
            conflict=any(i==j and (a==b or '*' in (a,b)) for i,a in ids for j,b in used)
            check(not conflict,'另一策略已占用相同密钥和合约，请使用独立子账户')
        CLAIMS[n]=ids


def release(n):
    RUN.discard(n)
    with GUARD:
        CLAIMS.pop(n,None)


def plan(x,vs,s):
    cfg=x['config']
    cross=x['name']=='A2'
    spec=parallel(lambda v:v.spec(),vs)
    money=number(cfg['cap'])
    weights=[D(1),D(1) if cross else number(s['beta'])]
    prices=[number(q['ask'] if s['direction']*(1-2*i)>0 else q['bid']) for i,q in enumerate(s['quotes'])]
    common=None
    if cross:
        # Exact common base quantity across different contract lot sizes.
        a,b=[u*step for u,step,_,_ in spec]
        scale=10**max(0,-a.as_tuple().exponent,-b.as_tuple().exponent)
        step=D(math.lcm(int(a*scale),int(b*scale)))/scale
        common=floor_step(money/(2*max(prices)),step)
    out=[]
    for i,(unit,step,minimum,tick) in enumerate(spec):
        price=prices[i]
        qty=common if cross else money*weights[i]/sum(weights)/price
        size=floor_step(qty/unit,step)
        check(size>=minimum and size>0,'预算不足最小合约数量')
        d=s['direction']*(1-2*i)
        stop=floor_step(price*(1-D('.08')*d),tick)
        check(stop>0 and (price-stop)*d>0,'初始保护价异常')
        out.append(dict(d=d,unit=str(unit),size=format(size,'f'),stop=format(stop,'f'),
                        exchange=vs[i].key.exchange,coin=vs[i].coin))
    notionals=[number(p['size'])*number(p['unit'])*prices[i] for i,p in enumerate(out)]
    if not cross:
        check(abs(notionals[1]/notionals[0]/weights[1]-1)<=D('.03'),'合约取整后对冲比例误差超过 3%')
    check(sum(notionals)<=money,'超出名义预算')
    return out


def submit(x,vs,plans,closing,why):
    check(not x['pending'],'请先核对未确认委托')
    intents=[dict(p,client='AR'+secrets.token_hex(13),closing=closing,reason=why) for p in plans]
    x['pending']=intents
    save(x)
    def send(i):
        item=dict(intents[i])
        try:
            item['id']=vs[i].send(item)
            fill=vs[i].confirm(item)
            return dict(fill,coin=item['coin'],exchange=item['exchange'],client=item['client'],reason=why,paper=x['paper'])
        except Exception:
            return None
    fills=parallel(send,[0,1])
    for i,f in enumerate(fills):
        if f:
            x['orders'].insert(0,f)
            intents[i]['confirmed']=f
    del x['orders'][300:]
    if not all(fills):
        save(x)
        # Flatten only an attributable position, never open a replacement leg.
        if not closing:
            def unwind(i):
                p=intents[i]
                try:
                    v=vs[i]
                    q=v.position()
                    if not q or q*p['d']<=0 or abs(q)>number(p['size']):
                        return None
                    order=dict(p,closing=True,client=p['rescue'],size=format(abs(q),'f'))
                    order['id']=v.send(order)
                    return dict(v.confirm(order),coin=p['coin'],exchange=p['exchange'],client=p['rescue'],
                                reason='双腿异常减仓',paper=x['paper'])
                except Exception:
                    return None
            for p in intents:
                p['rescue']='AR'+secrets.token_hex(13)
            save(x)
            for f in parallel(unwind,[0,1]):
                if f:
                    x['orders'].insert(0,f)
            save(x)
        raise Halt('成交未完全确认，已暂停。请立即核对两边持仓、普通单和止损单，勿重复下单')
    if closing:
        x['lastResult']=pnl(x,[f['price'] for f in fills])
        x['position']=[]
        x.pop('mark',None)
    else:
        x['position']=[dict(p,entry=f['price'],qty=f['qty'],time=f['time'],client=f['client']) for p,f in zip(plans,fills)]
    x['pending']=[]
    save(x)


def pnl(x,prices):
    gross=fees=0
    for p,price in zip(x['position'],prices):
        gross+=(price-p['entry'])*p['d']*p['qty']
        fees+=(price+p['entry'])*p['qty']*x['config']['fee']/10000
    return dict(gross=gross,fee=fees,net=gross-fees)


def tick(x):
    if x['name']=='A5':
        from radar_execution import execute
        return execute(x)
    n,c=x['name'],x['config']
    vs=venues(x)
    pos=x['position']
    if pos:
        verify(vs,pos,x)
        if n=='A2' and now_ms()>=x['settle']+30000:
            submit(x,vs,pos,True,'结算窗口结束')
            verify(vs,[])
            if not x['enabled']:
                release(n)
            return
    s=scan(n,c,KEYS[n])
    x.update(signal=s,error='')
    t=now_ms()
    if pos:
        prices=[q['bid'] if p['d']==1 else q['ask'] for p,q in zip(pos,s['quotes'])]
        x['mark']=pnl(x,prices)
        why=''
        if x['mark']['net']<=-c['cap']*c['loss']/100:
            why='组合止损'
        elif n=='A1':
            if abs(s['z'])>=3.5 or not .25<=s['beta']<=3:
                why='价差或对冲系数异常'
            elif pos[0]['d']*s['z']>=-.3:
                why='价差回归'
        elif t>=x['settle']+30000:
            why='结算窗口结束'
        elif t<x['settle'] and (s['side']!=pos[0]['d'] or s['times']!=[x['settle']]*2 or s['gross']==0):
            why='费率反转或结算时间变化'
        if why:
            submit(x,vs,pos,True,why)
            verify(vs,[])
            if not x['enabled']:
                release(n)
    elif x['enabled'] and s['direction']:
        signal=s.get('end') or s['times'][0]
        if signal<=x.get('used',0):
            return
        if n=='A1' and signal<x['started']:
            return
        verify(vs,[])
        x['balances']=balances(vs)
        need=c['cap']/(2 if n=='A2' else 1)
        check(all(a['available']>=need for a in x['balances']),'可用余额不足')
        plans=plan(x,vs,s)
        check(all(abs(now_ms()-q['at'])<15000 for q in s['quotes']),'下单前报价过期')
        if n=='A2' and signal-now_ms()<60000:
            return
        x.update(used=signal,settle=signal)
        submit(x,vs,plans,False,'价差偏离' if n=='A1' else '资金费率差')


def halt(x,exc):
    release(x['name'])
    x.update(enabled=False,error=str(exc) if isinstance(exc,Halt) else '行情或执行异常，已暂停，请立即核对交易所')
    save(x)


def step(n):
    with LOCK[n]:
        if n not in RUN:
            return
        x=read(n)
        try:
            tick(x)
            save(x)
        except Exception as exc:
            halt(x,exc)


async def loop(n):
    while True:
        if n in RUN:
            try:
                await asyncio.to_thread(step,n)
            except Exception:
                release(n)
                logging.error('Arbitrage storage failure %s',n)
        await asyncio.sleep(15)


async def worker():
    await asyncio.gather(*(loop(n) for n in NAMES))


def command(n,b):
    with LOCK[n]:
        x=read(n)
        if n=='A5':
            from radar_execution import control
            return control(x,b)
        action=b.get('action')
        if action=='connect':
            check(n not in RUN and type(b.get('paper')) is bool,'请先停止或选择环境')
            c=settings(n,b)
            keys={}
            for ex,_ in legs(n,c):
                raw=b['keys'][ex]
                fields=[raw.get(k) for k in ('key','secret','passphrase')]
                check(all(isinstance(v,str) and 0<len(v.strip())<=256 for v in fields),'请完整填写凭据')
                keys[ex]=creds.Creds(ex,*[v.strip() for v in fields],paper=b['paper'],label='arb-'+n)
            ids={e:fingerprint(k) for e,k in keys.items()}
            if x['pending'] or x['position']:
                check(ids==x['ids'] and c==x['config'],'有待管理仓位，请按原账户与原参数连接')
            if ids!=x.get('ids') or c!=x.get('config'):
                x=dict(name=n,enabled=False,position=[],orders=[],pending=[],error='')
            vs=[Venue(keys[e],coin) for e,coin in legs(n,c)]
            x.update(enabled=False,config=c,paper=b['paper'],ids=ids,balances=balances(vs),
                     hints={e:k.masked_key for e,k in keys.items()},session=secrets.token_hex(12))
            save(x)
            KEYS[n]=keys
            return view(x)
        check(x.get('session') and b.get('session')==x['session'] and b.get('paper') is x['paper'],'账户状态已变化，请刷新')
        vs=venues(x)
        if action in ('start','flat','clear'):
            phrase=('已核对空仓' if action=='clear' else '模拟' if x['paper'] else '实盘')+n
            check(b.get('confirm')==phrase,'请确认执行环境')
        if action=='start':
            check(n not in RUN and not x['pending'],'已运行或有待核对订单')
            verify(vs,x['position'])
            x['balances']=balances(vs)
            reserve(x)
            x.update(started=now_ms(),enabled=True,error='',session=secrets.token_hex(12))
            try:
                save(x)
            except Exception:
                release(n)
                raise
            RUN.add(n)
            return view(x)
        if action=='stop':
            x['enabled']=False
            if not x['position']:
                release(n)
        elif action=='flat':
            check(x['position'] and not x['pending'],'无可平仓位或委托待核对')
            x['enabled']=False
            try:
                verify(vs,x['position'],x)
                submit(x,vs,x['position'],True,'手动退出')
                verify(vs,[])
                x['error']=''
                release(n)
            except Exception as exc:
                halt(x,exc)
        elif action=='clear':
            check(n not in RUN,'请先停止')
            verify(vs,[])
            x.update(error='',pending=[],position=[],enabled=False)
            x.pop('mark',None)
        elif action=='disconnect':
            check(n not in RUN and not x['pending'] and not x['position'],'请先停止并核对持仓')
            KEYS.pop(n,None)
            x['enabled']=False
        elif action=='balance':
            x['balances']=balances(vs)
        else:
            raise Halt('操作无效')
        save(x)
        return view(x)


@router.get('/preview')
def preview(name:str,exchange:str='okx',coin:str='BTC',period:str='15m'):
    try:
        c=settings(name,locals())
        k=(name,exchange,coin,period)
        with REFRESH:
            cached=PREVIEW.get(k)
            if not cached or now_ms()-cached['at']>12000:
                PREVIEW[k]=scan(name,c)
            return PREVIEW[k]
    except Exception as exc:
        raise HTTPException(503,str(exc) if isinstance(exc,Halt) else '公开行情不可用，请稍后刷新') from None


@router.get('/account')
def status(request:Request,response:Response):
    authorize(request,allow_http=True)
    response.headers['Cache-Control']='no-store'
    result={}
    for n in NAMES:
        with LOCK[n]:
            result[n]=view(read(n))
    return result


@router.post('/account')
async def update(request:Request):
    authorize(request,allow_http=True)
    if request.headers.get('content-type','').split(';')[0]!='application/json':
        raise HTTPException(415,'仅支持 JSON')
    try:
        b=await request.json()
        n=b.get('name')
        check(n in NAMES,'策略无效')
        return await asyncio.to_thread(command,n,b)
    except Exception as exc:
        raise HTTPException(409,str(exc) if isinstance(exc,Halt) else '操作未确认，请核对凭据、参数和交易所状态') from None
