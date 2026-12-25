"""ETH V6-C paper fills. Only completed quarter-hours may generate signals."""
from eth_strategy import H, FEE, MODEL, VERSION as MODEL_ID, signal, book

Q = H // 4
VERSION = 'V6-C-1.5-' + MODEL_ID


def evaluate(hours, i, quarters, j, model=MODEL):
    t = quarters[j][0]
    if hours[i][0] != t // H * H or j < 340:
        raise ValueError('行情周期不匹配')
    s = signal(hours, i, model)
    c = [hours[i-1-24*k][4] for k in range(31)]
    er = (c[0]-c[-1]) / (sum(abs(x-y) for x,y in zip(c,c[1:])) or 1)
    w = hours[i-720:i]
    width = max(x[2] for x in w)/min(x[3] for x in w)-1
    long = t % H == 0 and s['ok'] and er >= -.2
    # Previous 20 complete 4h blocks as of the signal candle's open.
    z = j - 1 - ((t-Q)//Q % 16)
    box = quarters[z-320:z]
    closes = [quarters[z-1-16*k][4] for k in range(21)]
    path = sum(abs(x-y) for x,y in zip(closes,closes[1:]))
    efficiency = abs(closes[0]-closes[-1])/(path or 1)
    hi,lo = max(x[2] for x in box),min(x[3] for x in box)
    mid = (hi+lo)/2
    _,op,h,l,close,*_ = quarters[j-1]
    edge = max(x[2] for x in quarters[j-33:j-1])
    r = 1.5*s['atr']
    short = (efficiency <= .30 and close >= hi-.25*(hi-lo)
             and h > edge > close and close < op and h-op >= (h-l)/3
             and close-mid >= max(.005*close,r)-1e-10)
    return dict(time=t, long=long, short=short, er=er, width=width,
                efficiency=efficiency, mid=mid, edge=edge, r=r,
                scale=s.get('scale',0)*(.2 if width<=.18 else 1),
                close=close, volume=s['volume'], depth=s['depth'])


def initial(amount=10000):
    return dict(model=VERSION, initial=amount, actual=book(amount), theory=book(amount),
                last=0, tick=None, signal=None, enabled=False, error='', revision=0,
                missed=0, audit=[])


def fill(b, t, price, reference, reason, quote=None, direction=0, s=None):
    p = b['position']
    d = p['d'] if p else direction
    side = -d if p else d
    at = t
    if quote:
        price = quote['ask'] if side==1 else quote['bid']
        at = quote['at']
    if p:
        qty = p['qty']
    else:
        scale = s['scale'] if d==1 or s.get('module')=='补充' else .75
        cap = scale * (.5 if s.get('flags') else 1)
        risk = .01*cap
        qty = b['cash']*min(cap/(price*(1+FEE)),risk/s['r'])
    fee = price*qty*FEE
    b['cash'] -= fee
    order = dict(time=at, signalTime=t, price=price, reference=reference, reason=reason,
                 qty=qty, fee=fee, slippage=side*(price/reference-1)*10000,
                 side=('平' if p else '开')+('多' if d==1 else '空'))
    if p:
        gross = d*qty*(price-p['entry'])
        b['cash'] += gross
        order.update(net=gross-fee-p['fee']-p['funding'],funding=p['funding'])
        b['position'] = None
    else:
        b['position'] = dict(time=t, entry=price, qty=qty, d=d, fee=fee, funding=0,
            r=s['r'], stop=price-d*s['r'], target=s.get('mid') if d<0 else None,
            low=price, due=t+(48 if d>0 else 24)*H)
    # Only the V14 strategy supplies flags. Keep legacy ledger fields intact.
    if not p and 'flags' in s:
        meta = dict(module=s.get('module','主策略'), flags=s['flags'], risk=risk,
                    origin=s.get('origin',t))
        b['position'].update(meta)
        order.update(meta)
    if p and 'module' in p:
        order.update({k:p[k] for k in ('module','flags','risk','origin')})
    b['orders'].insert(0,order)


def short_tick(b, q):
    p = b['position']
    if not p or p['d']>0 or p.get('pending'):
        return
    if q['ask']>=p['stop'] or q['ask']<=p['target']:
        stop = q['ask']>=p['stop']
        fill(b,q['at'],0,p['stop'] if stop else p['target'],
             '空头止损' if stop else '空头止盈',q)


def advance(b,s,row,prev,allow,quote=None,current=True):
    t,opening,*_,rate = row
    p = b['position']
    reason,reference = '',opening
    intrabar = False
    if p:
        if p.get('pending'):
            reason,reference = p['pending']
        elif p['d']<0:
            _,op,h,l,*_ = prev
            if op<=p['target'] or (h<p['stop'] and l<=p['target']):
                reason,reference,intrabar = '空头止盈',p['target'],True
            elif h>=p['stop']:
                reason,reference,intrabar = '空头止损',max(op,p['stop']),True
            elif t>=p['due']:
                reason = '空头到期'
            elif allow and s['long']:
                reason = '多头优先'
        else:
            p['low'] = min(p['low'],prev[3])
            if t-p['time']==2*Q and p['entry']-p['low']>=.7*p['r']:
                reason = '30分钟浮亏保护'
            if t%H==0:
                p['stop'] = max(p['stop'],prev[4]-2*p['r'])
                if prev[4]<=p['stop']:
                    reason = reason or '多头移动止损'
            if t>=p['due']:
                reason = reason or '多头到期'
        if not intrabar or quote:
            cost = p['d']*p['qty']*opening*rate
            b['cash'] -= cost
            p['funding'] += cost
        if reason:
            if quote and not current:
                p['pending'] = [reason,reference]
            else:
                fill(b,t,reference,reference,reason,quote)
    if allow and not b['position'] and b['cash']>0:
        if s['long']:
            fill(b,t,opening,opening,'放量突破',quote,1,s)
        elif s['short'] and (quote['bid'] if quote else opening)>s['mid']:
            fill(b,t,opening,opening,'扫损反转',quote,-1,s)

