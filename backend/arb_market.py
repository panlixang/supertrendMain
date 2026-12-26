"""Public previews and environment-specific executable quotes for USDT swaps."""
import json
import math
import statistics
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlencode

from eth_service import now_ms
from structure_venue import Venue, check, Halt

STEPS = {'5m':300000,'15m':900000,'1h':3600000}
HOST = {'okx':'https://www.okx.com/api/v5/', 'bitget':'https://api.bitget.com/api/v2/mix/'}


def parallel(fn, items):
    with ThreadPoolExecutor(max_workers=len(items)) as pool:
        return list(pool.map(fn,items))


def numeric(x):
    v=float(x)
    check(math.isfinite(v),'数值无效')
    return v


def settings(name,b):
    check(name in ('A1','A2'),'策略无效')
    c=dict(exchange=b.get('exchange','okx'),coin=b.get('coin','BTC'),period=b.get('period','15m'))
    check(c['exchange'] in HOST and c['coin'] in ('BTC','ETH') and c['period'] in STEPS,'品种或周期无效')
    for field,default,lo,hi in [('cap',500,20,1000000),('fee',6,0,100),('slip',2,0,100),
                                ('loss',2,.1,10),('edge',2,0,100)]:
        v=numeric(b.get(field,default))
        check(lo<=v<=hi,f'{field} 范围 {lo}–{hi}')
        c[field]=v
    return c


def legs(name,c):
    if name=='A1':
        return [(c['exchange'],coin) for coin in ('ETH','BTC')]
    return [(ex,c['coin']) for ex in HOST]


def fetch(ex,coin,key,kind,period):
    bg=ex=='bitget'
    symbol=coin+'USDT'
    params=dict(productType='USDT-FUTURES',symbol=symbol) if bg else dict(instId=coin+'-USDT-SWAP')
    if kind=='bars':
        path='market/candles'
        params['granularity' if bg else 'bar']='1H' if period=='1h' else period
        params['limit']='130'
    elif kind=='rate':
        path='market/current-fund-rate' if bg else 'public/funding-rate'
    else:
        path='market/ticker'
    if key:
        rows=Venue(key,coin).request(path,params)
    else:
        req=urllib.request.Request(HOST[ex]+path+'?'+urlencode(params),headers={'User-Agent':'Supertrend/1.0'})
        with urllib.request.urlopen(req,timeout=7) as r:
            data=json.load(r)
        check(str(data['code']) in ('0','00000'),'公开行情请求失败')
        rows=data['data']
    if kind=='bars':
        return {int(x[0]):numeric(x[4]) for x in rows if bg or x[8]=='1'}
    x=rows[0]
    check(x['symbol' if bg else 'instId']==params['symbol' if bg else 'instId'],'行情品种不符')
    if kind=='rate':
        return numeric(x['fundingRate']),int(x['nextUpdate' if bg else 'fundingTime'])
    return dict(exchange=ex,coin=coin,at=int(x['ts']),bid=numeric(x['bidPr' if bg else 'bidPx']),
                ask=numeric(x['askPr' if bg else 'askPx']))


def pair(a,b,step,now):
    end=now//step*step
    times=range(end-121*step,end,step)
    check(all(t in a and t in b for t in times),'已收盘 K 线不足或时间未对齐')
    y=[math.log(a[t]) for t in times]
    x=[math.log(b[t]) for t in times]
    # Fit on the preceding 120 bars. Score the newly closed bar out of sample.
    check(statistics.variance(x[:-1])>1e-12,'BTC 波动不足')
    beta=statistics.covariance(x[:-1],y[:-1])/statistics.variance(x[:-1])
    spread=[v-beta*u for u,v in zip(x,y)]
    sd=statistics.stdev(spread[:-1])
    check(sd>1e-8,'价差波动不足')
    mu=statistics.mean(spread[:-1])
    z=[(v-mu)/sd for v in spread]
    return dict(beta=beta,z=z[-1],series=z,end=end,sd=sd)


def scan(name,c,keys=None):
    routes=legs(name,c)
    now=now_ms()
    def get(task):
        i,kind=task
        ex,coin=routes[i]
        return fetch(ex,coin,keys[ex] if keys else None,kind,c['period'])
    a,b,q,r=parallel(get,[(0,'bars' if name=='A1' else 'rate'),(1,'bars' if name=='A1' else 'rate'),
                          (0,'quote'),(1,'quote')])
    now=now_ms()
    for x in (q,r):
        check(0<x['bid']<=x['ask'] and abs(now-x['at'])<15000,'报价异常或过期')
    check(abs(q['at']-r['at'])<5000,'双腿报价相差超过 5 秒')
    s=dict(at=now,quotes=[q,r],direction=0)
    if name=='A1':
        s.update(pair(a,b,STEPS[c['period']],now))
        beta,z=s['beta'],s['z']
        w=beta if beta>0 else 1
        s['gross']=max(0,abs(z)-.3)*s['sd']*10000/(1+w)
        eligible=.25<=beta<=3 and 2<=abs(z)<3.5
        side=-1 if z>0 else 1
        s['reason']='等待 2 ≤ |Z| < 3.5 且 β 在 0.25–3'
    else:
        w=1
        delta=a[0]-b[0]
        s.update(rates=[a[0],b[0]],times=[a[1],b[1]],gross=abs(delta)*5000)
        side=-1 if delta>0 else 1
        eligible=a[1]==b[1] and 60000<a[1]-now<=1800000
        s['reason']='等待两边同一结算时间且距结算 1–30 分钟'
    mid=lambda x:(x['ask']+x['bid'])/2
    spread=lambda x:(x['ask']-x['bid'])/mid(x)*10000
    s['spreadCost']=(spread(q)+w*spread(r))/(1+w)
    s['cost']=2*(c['fee']+c['slip'])+s['spreadCost']
    s['edge']=s['gross']-s['cost']
    s['eligible']=eligible
    if eligible:
        if s['edge']>c['edge']:
            s.update(direction=side,reason='符合开仓条件')
        else:
            s['reason']='扣预计成本后未超过门槛'
    s['side']=side
    s['costU']=c['cap']*s['cost']/10000
    s['edgeU']=c['cap']*s['edge']/10000
    return s
