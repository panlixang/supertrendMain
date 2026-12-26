"""A5 read-only public feeds and a separate local paper ledger. No account API."""
import asyncio
import json
import logging
import math
import sqlite3
from strategy_archive import ledger, record
import statistics
from contextlib import closing
from pathlib import Path
from fastapi import APIRouter, Response
import radar_feed as feed
from arb_observe import Tracker
from radar_feed import D, cf, ms

router=APIRouter(prefix='/api/arb')
DB=Path(__file__).with_name('arb-radar.sqlite3')
CACHE={}
LATEST={'at':0}
EXECUTION_ROUTE=None
PUBLIC_PAIRS=(0,{})
CAP=100
FEE=.0006
SLIP=.0002

def recent(v):
    e,s=v['ex'],v['symbol']
    url={'bn':feed.bn+'klines?symbol='+s+'&interval=1m&limit=65',
         'ok':feed.ok+'market/candles?instId='+s+'&bar=1m&limit=65',
         'bg':feed.bg+'candles?productType=USDT-FUTURES&granularity=1m&limit=65&symbol='+s}[e]
    return {int(r[0]):float(r[4]) for r in feed.get(url) if float(r[5])>0 and (e!='ok' or r[8]=='1')}

def risk(a,b,now,minutes):
    end=now//60000*60000
    times=range(end-61*60000,end,60000)
    if not all(t in a and t in b and a[t]>0 and b[t]>0 for t in times):
        raise ValueError('缺少同步收盘价')
    # Directional basis = short venue price minus long venue price.
    levels=[10000*math.log(b[t]/a[t]) for t in times]
    diff=[v-u for u,v in zip(levels,levels[1:])]
    horizon=max(1,min(31,math.ceil(minutes)+1))
    worst=max(levels[i+horizon]-levels[i] for i in range(len(levels)-horizon))
    leg=sorted(max(abs(math.log(x[t]/x[t-60000])) for x in (a,b))*10000 for t in list(times)[1:])[56]
    basis=max(10,worst,2*statistics.stdev(diff)*math.sqrt(horizon))
    return dict(basisRisk=basis,legRisk=leg,vol=statistics.stdev(diff),window=horizon)

def score(r,history,now):
    c=r['coin']
    r['minutes']=(r['settle']-now)/60000
    r.update(risk(history[c,r['long']],history[c,r['short']],now,r['minutes']))
    stress=r['netBp']-max(0,r['fundBp'])*.25-r['basisRisk']-r['legRisk']
    r['stress']=stress
    if not 2<=r['minutes']<=30:return '等待结算窗口'
    if r['netBp']<10:return '净空间不足'
    if stress<=0:return '波动风险过高'
    return '通过'

def collect(items,fn):
    def attempt(item):
        try:return item,fn(item)
        except Exception:return item,None
    with cf.ThreadPoolExecutor(10) as pool:
        return {k:v for k,v in pool.map(attempt,items) if v is not None}

def market(p):
    global PUBLIC_PAIRS
    now=ms()
    def load(k):
        if k.endswith('Spec') and k in CACHE and now-CACHE[k][0]<600000:
            return CACHE[k][1]
        data=feed.get(feed.urls[k])
        if k.endswith('Spec'):CACHE[k]=(now,data)
        return data
    data=collect(feed.urls,load)
    now=ms()
    pairs=feed.quotes(data,now)
    PUBLIC_PAIRS=(now,pairs)
    rows=feed.candidates(pairs,now)
    ranking=sorted([dict(coin=c,ex=e,rate=v['rate'],when=v['ft']) for c,g in pairs.items()
                    for e,v in g.items() if len(g)>1],key=lambda x:-abs(x['rate']))[:20]
    active=[r for r in rows if 2<=r['minutes']<=30 and r['fundBp']>0]
    pick=active[:10]+rows[:5]+sorted(rows,key=lambda r:-r['entryBp'])[:3]
    subset={route(r):r for r in pick}
    if EXECUTION_ROUTE:
        for r in rows:
            if route(r)==EXECUTION_ROUTE:subset[EXECUTION_ROUTE]=r
    if p:
        for r in rows:
            if route(r)==route(p):subset[route(r)]=r
    keys={(c,e) for c,l,s in subset for e in (l,s)}
    if p:keys.update((p['coin'],p[k]) for k in ('long','short'))
    def candles(k):
        c,e=k
        if k not in CACHE or CACHE[k][0]!=now//60000:
            CACHE[k]=(now//60000,recent(pairs[c][e]))
        return CACHE[k][1]
    history=collect(keys,candles)
    def depth(k):
        c,e=k
        return feed.book((c,pairs[c][e]))
    books={c+'_'+e:v for (c,e),v in collect(keys,depth).items()}
    end=ms()
    checked=[]
    for r in subset.values():
        try:
            x=feed.calc(r,pairs,books,CAP,end)
        except (KeyError,IndexError,ArithmeticError,ValueError):
            continue
        try:x['status']=score(x,history,end)
        except (KeyError,ValueError,ArithmeticError):x['status']='分钟行情不足'
        if end-now>20000:x['status']='扫描超时'
        if min(x['buy'],x['sell'])<=0 or max(x['buy'],x['sell'])*x['qty']>CAP+1e-6:
            x['status']='超预算'
        checked.append(x)
    return dict(at=end,coins=len({r['coin'] for r in rows}),pairs=len(rows)//2,
                active=len(active),checked=sorted(checked,key=lambda r:-r['netBp']),
                rejected=len(subset)-len(checked),ranking=ranking,
                sources={e:sum(e in v for v in pairs.values()) for e in ['bn','bg','ok']}),pairs,books

def route(r):
    return r['coin'],r['long'],r['short']

def empty():
    return dict(position=None,streak={},used={},closed=[],total=0,won=0,pnl=0,fees=0,
                peak=0,dd=0,days={},last=0)

def measure(p,pairs,books,now):
    c,l,s=route(p)
    a,b=books[c+'_'+l],books[c+'_'+s]
    if max(abs(v['ts']-now) for v in (a,b))>10000 or abs(a['ts']-b['ts'])>2500:
        raise ValueError('延迟')
    q=D(str(p['qty']))
    sellL=feed.fill(a['bids'],pairs[c][l]['unit'],q)
    buyS=feed.fill(b['asks'],pairs[c][s]['unit'],q)
    gross=p['qty']*((sellL-p['buy'])+(p['sell']-buyS))
    turnover=p['qty']*(sellL+buyS+p['buy']+p['sell'])
    p.update(markAt=now,closeLong=sellL,closeShort=buyS,gross=gross,fee=turnover*FEE,
             slippage=turnover*SLIP,net=gross+p['funding']-turnover*(FEE+SLIP),
             worstLeg=min(sellL/p['buy']-1,1-buyS/p['sell']))
    p['worst']=min(p.get('worst',0),p['net'])

def advance(state,snap,pairs,books):
    now=snap['at']
    day=feed.stamp(now)[:10]
    daily=state['days'].setdefault(day,dict(signals=0,count=0,net=0))
    continuous=0<now-state['last']<=60000
    old=state['streak'] if continuous else {}
    state.update(last=now,streak={},used={k:v for k,v in state['used'].items() if v>now})
    p=state['position']
    choices=[]
    for r in snap['checked']:
        if r['status']!='通过':continue
        key='|'.join(route(r))+'|'+str(r['settle'])
        count=old.get(key,0)+1
        state['streak'][key]=r['count']=count
        if count==3:daily['signals']+=1
        if count>=3 and r['coin'] not in state['used']:choices.append(r)
    snap['warning']=''
    if p:
        c,l,s=route(p)
        r=next((x for x in snap['checked'] if route(x)==route(p)),None)
        if now>=p['settle'] and not p['settled']:
            p['settled']=True
            # Never book a stale funding forecast following downtime.
            p['uncertain']=p['settle']-p['forecastAt']>60000
            if not p['uncertain']:p['funding']=p['forecast']
        try:measure(p,pairs,books,now)
        except (KeyError,ValueError,ArithmeticError):
            snap['warning']='持仓盘口缺失或深度不足，保留上次估值，等待恢复'
            return
        reason=''
        if p['net']<=-p['notional']*.01:reason='组合亏损达 1%'
        elif p['worstLeg']<=-.04:reason='单腿亏损达 4%'
        elif now>=p['settle']+30000:reason='结算后退出'
        elif not p['settled']:
            if not r or r['settle']!=p['settle']:reason='费率或结算时间异常'
            else:
                p.update(forecast=r['fundBp']*p['notional']/10000,forecastAt=now)
                if r['fundBp']<=0:reason='费率反转'
                elif r.get('stress',-1)<=0:reason='风险上升'
                elif r['status']=='通过' and p['remaining']>0 and continuous:
                    increment=min(p['remaining'],p['slice'])
                    q=feed.lot(pairs[c][l]['step'],pairs[c][s]['step'])
                    amount=q*(D(str(increment))//q)
                    total=D(str(p['qty']))+amount
                    if amount>0 and float(total)<=r['qty'] and float(total)*max(r['buy'],r['sell'])<=CAP:
                        # Ensure the whole position can still exit on both books.
                        tmp=dict(p,qty=float(total))
                        try:measure(tmp,pairs,books,now)
                        except (KeyError,ValueError,ArithmeticError):pass
                        else:
                            for k in ('buy','sell'):
                                p[k]=(p[k]*p['qty']+r[k]*float(amount))/float(total)
                            p.update(qty=float(total),remaining=float(D(str(p['remaining']))-amount),
                                     slices=p['slices']+1,notional=float(total)*(p['buy']+p['sell'])/2)
                            p['forecast']=r['fundBp']*p['notional']/10000
                            measure(p,pairs,books,now)
        if reason:
            p.update(exit=now,reason=reason)
            state['closed'].insert(0,p)
            del state['closed'][100:]
            state['position']=None
            state['total']+=1
            state['won']+=int(p['net']>0)
            state['pnl']+=p['net']
            state['fees']+=p['fee']
            daily['count']+=1
            daily['net']+=p['net']
    elif choices:
        r=max(choices,key=lambda v:v['stress'])
        p={k:r[k] for k in ('coin','long','short','buy','sell','qty','settle')}
        c,l,s=route(p)
        vs=[pairs[c][l],pairs[c][s]]
        step=feed.lot(vs[0]['step'],vs[1]['step'])
        target=D(str(p['qty']))
        portion=(target//(3*step))*step
        if any(portion<v['mn'] or portion*D(str(price))<v['floor'] for v,price in zip(vs,(p['buy'],p['sell']))):
            portion=target
        # Use the same conservative full-size VWAP for each simulated slice.
        p.update(qty=float(portion),remaining=float(min(target,3*portion)-portion),slice=float(portion),slices=1)
        nominal=p['qty']*(p['buy']+p['sell'])/2
        p.update(entry=now,funding=0,settled=False,uncertain=False,forecastAt=now,
                 notional=nominal,forecast=r['fundBp']*nominal/10000)
        measure(p,pairs,books,now)
        state['position']=p
        state['used'][p['coin']]=p['settle']
    v=state['pnl']+(state['position'] or {}).get('net',0)
    state['peak']=max(v,state['peak'])
    state['dd']=max(state['dd'],state['peak']-v)

def cycle(observer=None):
    global LATEST
    with closing(sqlite3.connect(DB)) as db,db:
        db.execute('CREATE TABLE IF NOT EXISTS paper(id INTEGER PRIMARY KEY,data TEXT)')
        db.execute('CREATE TABLE IF NOT EXISTS scans(at INTEGER PRIMARY KEY,data TEXT)')
        row=db.execute('SELECT data FROM paper WHERE id=1').fetchone()
        state=json.loads(row[0]) if row else empty()
        snap,pairs,books=market(state['position'])
        if '_saved_closed' not in state:
            ledger(db,'A5',state,'closed','total')
        advance(state,snap,pairs,books)
        now=snap['at']
        ledger(db,'A5',state,'closed','total')
        if state['position']:
            record(db,'A5','position',now,state['position'])
        record(db,'A5','review',now,snap['checked'])
        db.execute('INSERT OR REPLACE INTO paper VALUES(1,?)',(json.dumps(state,allow_nan=False),))
        if now//60000!=LATEST.get('at',0)//60000:
            archive=dict(snap,books=books,units={c+'_'+e:str(pairs[c][e]['unit']) for c in pairs
                          for e in pairs[c] if c+'_'+e in books})
            db.execute('INSERT OR REPLACE INTO scans VALUES(?,?)',(now,json.dumps(archive,allow_nan=False),))
    if observer:
        snap['observation']=observer.update(now,snap['checked'],books,pairs)
        try:
            with closing(sqlite3.connect(DB)) as store:
                observer.save(store)
        except sqlite3.Error:
            logging.exception('A5 observation save')
    LATEST=dict(snap,account=state)

@router.get('/radar')
def view(response:Response):
    response.headers['Cache-Control']='no-store'
    return LATEST

async def worker():
    observer=Tracker('A5')
    try:
        with closing(sqlite3.connect(DB)) as store:
            observer.restore(store)
    except sqlite3.Error:
        logging.exception('A5 observation restore')
    global LATEST
    while True:
        try:await asyncio.to_thread(cycle,observer)
        except Exception:
            logging.exception('A5 public scan failed')
            LATEST=dict(LATEST,warning='本轮失败，等待下一轮公开行情')
        await asyncio.sleep(15)
