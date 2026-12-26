"""A5 execution is armed separately from the public paper radar."""
import secrets
import arbitrage as arb
import arb_radar as radar
import radar_feed as feed
import creds
from radar_venue import EXCHANGES,venue,valid
from structure_venue import check,number,D,Halt,floor_step

NAME='A5'


def clients(x):
    keys=arb.KEYS.get(NAME)
    check(keys and x['ids']=={e:arb.fingerprint(k) for e,k in keys.items()}
          and all(k.paper is x['paper'] for k in keys.values()),'请重连原账户和环境')
    return keys


def pair(x):
    keys=clients(x)
    return [venue(keys[e],x['coin']) for e in x['route']]


def balances(keys):
    def balance(k):
        return venue(keys[k],'BTC').account()
    return dict(zip(keys,arb.parallel(balance,list(keys))))


def connect(x,b):
    check(NAME not in arb.RUN and type(b.get('paper')) is bool,'请先停止并选择环境')
    check(NAME not in arb.KEYS,'请先断开原连接')
    raw=b.get('keys')
    check(isinstance(raw,dict) and 2<=len(raw)<=3 and set(raw)<=set(EXCHANGES),'请配置两家或三家交易所')
    cap=number(b['cap'])
    check(10<=cap<=1000000,'每腿预算须在 10 至 1000000 U')
    coins=b.get('coins',[])
    check(isinstance(coins,list) and len(coins)<=200 and all(valid(c) for c in coins),'请使用币种代码，例如 BTC、ETH')
    config=dict(cap=float(cap),coins=sorted(set(coins)),fee=6)
    keys={}
    for e,v in raw.items():
        args=[v.get(k) for k in (['key','secret'] if e=='bn' else ['key','secret','passphrase'])]
        check(all(isinstance(a,str) and 0<len(a.strip())<=256 for a in args),'请完整填写所选交易所凭据')
        keys[e]=creds.Creds(EXCHANGES[e],*[a.strip() for a in args],paper=b['paper'],label='arb-A5')
    ids={e:arb.fingerprint(k) for e,k in keys.items()}
    if x['pending'] or x['position']:
        check(ids==x['ids'] and config==x['config'],'持仓或委托待处理，须重连原账户及原参数')
    if ids!=x.get('ids') or config!=x.get('config'):
        x=dict(name=NAME,position=[],pending=[],orders=[],error='')
    x.update(config=config,ids=ids,balances=balances(keys),enabled=False,
             paper=b['paper'],hints={e:k.masked_key for e,k in keys.items()},session=secrets.token_hex(12))
    arb.save(x)
    arb.KEYS[NAME]=keys
    return arb.view(x)


def close(x,vs,reason):
    prev=x['position']
    arb.submit(x,vs,prev,True,reason)
    radar.EXECUTION_ROUTE=None
    arb.verify(vs,[])
    for p,v in zip(prev,vs):
        if v.key.exchange=='binance':
            v.cancel_stop(p['client'])
    x.update(note=reason,error='')
    if not x['enabled']:arb.release(NAME)


def control(x,b):
    action=b.get('action')
    if action=='connect':return connect(x,b)
    check(x['session'] and x['session']==b.get('session') and x['paper'] is b.get('paper'),'环境或会话已变化，请刷新')
    keys=clients(x)
    if action in ('start','flat','clear'):
        prefix='已核对空仓' if action=='clear' else '模拟' if x['paper'] else '实盘'
        check(b.get('confirm')==prefix+NAME,'请确认 A5 执行环境')
    if action=='start':
        check(NAME not in arb.RUN and not x['pending'],'已运行或存在待核对订单')
        x['balances']=balances(keys)
        if x['position']:arb.verify(pair(x),x['position'])
        else:check(all(v['available']>=x['config']['cap'] for v in x['balances'].values()),'请确保每家交易所可用 USDT 不低于单腿预算')
        arb.reserve(x)
        x.update(enabled=True,started=arb.now_ms(),error='',note='等待启动后的新信号',
                 session=secrets.token_hex(12),counts={},lastScan=0)
        try:arb.save(x)
        except Exception:
            arb.release(NAME)
            raise
        arb.RUN.add(NAME)
        if x['position']:radar.EXECUTION_ROUTE=(x['coin'],*x['route'])
        return arb.view(x)
    if action=='stop':
        x.update(enabled=False,note='仅管理现有持仓' if x['position'] else '已停止')
        if not x['position']:arb.release(NAME)
    elif action=='balance':
        x['balances']=balances(keys)
    elif action=='disconnect':
        check(NAME not in arb.RUN and not x['pending'] and not x['position'],'须先停止并核对持仓')
        arb.KEYS.pop(NAME,None)
        x.update(enabled=False,session='',note='密钥已清除')
    elif action=='flat':
        check(x['position'] and not x['pending'],'请先核对订单状态')
        x['enabled']=False
        try:
            vs=pair(x)
            arb.verify(vs,x['position'],x)
            close(x,vs,'手动退出')
        except Exception as exc:arb.halt(x,exc)
    elif action=='clear':
        check(NAME not in arb.RUN and (x['position'] or x['pending']),'请先核对两侧仓位和条件单')
        arb.verify(pair(x),[])
        radar.EXECUTION_ROUTE=None
        x.update(position=[],pending=[],error='',note='已解除跟踪',enabled=False)
        x.pop('mark',None)
    else:raise Halt('不支持的操作')
    arb.save(x)
    return arb.view(x)


def fee_event(vs,t):
    rates=arb.parallel(lambda v:v.funding(),vs)
    check(min(row[0] for row in rates)==t,'执行环境结算时间已变化')
    return float(sum(rate*(2*i-1) for i,(when,rate) in enumerate(rates) if when==t)*10000)


def prepare(x,r,vs):
    arb.verify(vs,[])
    cap=x['config']['cap']
    check(all(v['available']>=cap for v in arb.balances(vs)),'余额不足')
    specs=[dict(spec,ex=e) for spec,e in zip(arb.parallel(lambda v:v.contract(),vs),x['route'])]
    for p in specs:check(min(p['unit'],p['step'],p['mn'],p['tick'])>0,'交易精度异常')
    funding=fee_event(vs,r['settle'])
    books=arb.parallel(lambda v:v.depth(),vs)
    c,l,s=radar.route(r)
    t=arb.now_ms()
    check(120000<=r['settle']-t<=1800000 and 0<=t-x['lastScan']<45000,'信号过期')
    q=feed.calc(dict(coin=c,long=l,short=s,fundBp=funding),{c:{l:specs[0],s:specs[1]}},
                {c+'_'+l:books[0],c+'_'+s:books[1]},cap,t)
    check(q['netBp']>=10 and q['netBp']-.25*funding-r['basisRisk']-r['legRisk']>0,'执行环境净收益或波动未通过')
    plans=[]
    for i,(p,k) in enumerate(zip(specs,['buy','sell'])):
        d=1-2*i
        price=number(q[k])
        qty=number(q['qty'])
        check(qty%p['step']==0 and qty*price<=number(cap),'数量精度异常或超预算')
        check(abs(price/number(r[k])-1)<=D('.005'),'执行环境偏离雷达超过 0.5%')
        stop=floor_step(price*(1-d*D('.08')),p['tick'])
        check(stop>0 and d*(price-stop)>0,'止损价格无效')
        plans.append(dict(exchange=vs[i].key.exchange,coin=c,size=format(qty/p['unit'],'f'),
                          unit=str(p['unit']),stop=format(stop,'f'),d=d))
    return plans


def manage(x,snap,now):
    vs=pair(x)
    pos=x['position']
    arb.verify(vs,pos,x)
    if now>=x['settle']+30000:
        return close(x,vs,'结算后退出')
    books=arb.parallel(lambda v:v.depth(),vs)
    prices=[]
    for p,b in zip(pos,books):
        check(abs(arb.now_ms()-b['ts'])<10000,'持仓盘口过期，请核对')
        unit=number(p['unit'])
        prices.append(feed.fill(b['bids' if p['d']==1 else 'asks'],unit,number(p['size'])*unit))
    x['mark']=arb.pnl(x,prices)
    nominal=sum(p['entry']*p['qty'] for p in pos)/2
    if x['mark']['net']<=-.01*nominal:return close(x,vs,'组合止损')
    if min(p['d']*(v/p['entry']-1) for p,v in zip(pos,prices))<=-.04:return close(x,vs,'单腿止损')
    if now>=x['settle']:return
    r=next((v for v in snap.get('checked',[]) if radar.route(v)==(x['coin'],*x['route'])),None)
    if not r or now-snap['at']>60000 or r['settle']!=x['settle'] or r.get('stress',-1)<=0:
        return close(x,vs,'雷达缺失或压力异常')
    if x['settle']-now>15000:
        try:fund=fee_event(vs,x['settle'])
        except Halt:return close(x,vs,'结算预估失效')
        if fund<=0:return close(x,vs,'资金费反转')
    x['note']='管理双腿持仓'


def execute(x):
    snap=radar.LATEST
    now=arb.now_ms()
    check(not x['pending'],'请核对未确认订单')
    if x['position']:
        return manage(x,snap,now)
    if not x['enabled']:return arb.release(NAME)
    at=snap['at']
    if not x['started']<at<=now or now-at>=45000:
        x.update(counts={},note='等待有效雷达')
        return
    if at==x['lastScan']:return
    old=x['counts'] if 0<at-x['lastScan']<=60000 else {}
    x.update(lastScan=at,counts={},note='等待通过三轮的已配置组合')
    allowed=x['config']['coins']
    keys=clients(x)
    for r in sorted(snap['checked'],key=lambda v:v.get('stress',-1),reverse=True):
        if arb.now_ms()-at>=45000 or radar.LATEST is not snap:break
        c,l,s=radar.route(r)
        if r['status']!='通过' or not valid(c) or l==s or not {l,s}<=keys.keys():continue
        if (allowed and c not in allowed) or x.get('used',{}).get(c,0)>=r['settle']:continue
        tag='|'.join((c,l,s,str(r['settle'])))
        count=old.get(tag,0)+1
        x['counts'][tag]=count
        if count<3:continue
        x.update(route=[l,s],coin=c,settle=r['settle'])
        vs=pair(x)
        try:plans=prepare(x,r,vs)
        except (ValueError,KeyError,IndexError,ArithmeticError,StopIteration,Halt) as exc:
            x['note']=c+' 已跳过 · '+(str(exc) if isinstance(exc,Halt) else '合约、精度或深度不匹配')
            x['counts'][tag]=0
            continue
        if radar.LATEST is not snap:
            x['note']='雷达已更新，等待下一轮复核'
            return
        x['used']={k:v for k,v in x.get('used',{}).items() if v>now}
        x['used'][c]=r['settle']
        arb.submit(x,vs,plans,False,'A5 资金费差')
        radar.EXECUTION_ROUTE=(c,l,s)
        x.update(note='双腿已确认',counts={})
        break
