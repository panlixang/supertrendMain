"""ETH V14-A. Indices i and j point to the first unclosed candles."""
import hashlib
import json
from pathlib import Path

import v6_strategy as core
from eth_strategy import H, aggregate

Q = core.Q
_raw = Path(__file__).with_name('v14-model.json').read_bytes()
MODEL = json.loads(_raw)
VERSION = 'V14-A-' + MODEL['from'][:10] + '-' + hashlib.sha256(_raw).hexdigest()[:12]


def initial(amount=10000):
    return dict(core.initial(amount), model=VERSION)


def edge(rows, d):
    return max(x[2] for x in rows) if d > 0 else min(x[3] for x in rows)


def pivot(hours, i, d, close, atr):
    end = i - hours[i][0] // H % 4
    levels = [edge(hours[k:k+4], d) for k in range(end-182*4, end, 4)]
    return any(0 < d*(levels[k]-close) <= atr and
               all(d*(levels[k]-levels[k+n]) > 0 for n in (-2,-1,1,2))
               for k in range(2, len(levels)-2))


def protection(hours, i, quarters, j, atr, d, limits):
    rows, n = (hours, i) if d > 0 else (quarters, j)
    _, op, high, low, close, volume, _ = rows[n-1]
    prior = rows[n-21:n-1]
    unit = atr[-2] if d > 0 else atr[-1]
    distance = d*(close-edge(prior,d))/unit
    ratio = volume*20/(sum(x[5] for x in prior) or 1)
    flags = ['突破过深'] if distance > limits['distance'] else []
    if ratio > limits['volume'] and (high-low)/unit > limits['range']:
        wick = high-max(close,op) if d > 0 else min(close,op)-low
        moves = [d*(rows[k][4]-rows[k-1][4]) for k in range(n-3,n)]
        if (wick/(high-low) > limits['wick'] or
                moves[-1]/(atr[-1]*ratio) < limits['eff'] or
                0 < moves[0] < moves[1] < moves[2] or
                atr[-1]*24 > limits['vol']*sum(atr[-25:-1]) or
                pivot(hours,i,d,close,atr[-1])):
            flags.append('放量衰竭')
    return flags


def spread(hours, end):
    values = [sum(x[4] for x in hours[end-n:end])/n for n in (10,30,60)]
    return max(values)-min(values)


def supplement(hours, i, atr, s):
    _, op, _, _, close, *_ = hours[i-1]
    d = 1 if close > op else -1
    level = edge(hours[i-21:i-1],d)
    if (s['volume'] < 1.5 or d*(close-op) <= 0 or d*(close-level) <= 0 or
            d*(close-hours[i-11][4]) <= 0):
        return None
    width = spread(hours,i-1)
    if width > .8*atr[-2] or width >= spread(hours,i-7):
        return None
    # Only events with a fully observed 24-hour outcome are eligible.
    moves = [d*(hours[k+24][4]-hours[k][4])/atr[k-i]
             for k in range(i-720,i-24)
             if d*(hours[k][4]-edge(hours[k-20:k],d)) > 0]
    push = sum(moves)/len(moves) if moves else None
    weak = len(moves) >= 5 and push <= 0
    return dict(d=d, edge=level, r=s['r'], origin=s['time'], heavy=s['volume']>=3,
                push=push, events=len(moves), flags=['推进不足'] if weak else [])


def evaluate(hours, i, quarters, j):
    s = core.evaluate(hours,i,quarters,j,MODEL)
    s.update(flags=[], extra=None)
    if s['time'] % H and not s['short']:
        return s
    atr = [v[0] for v in aggregate(hours[i-1200:i],1)]
    if s['long'] or s['short']:
        d = 1 if s['long'] else -1
        s['flags'] = protection(hours,i,quarters,j,atr,d,MODEL['limits'][str(d)])
    elif not s['time'] % H:
        s['extra'] = supplement(hours,i,atr,s)
    return s


def short_tick(b, q):
    p = b['position']
    if not p or p.get('module') != '补充':
        return core.short_tick(b,q)
    px = q['bid'] if p['d'] > 0 else q['ask']
    if not p.get('pending') and p['d']*(px-p['stop']) <= 0:
        core.fill(b,q['at'],px,p['stop'],'补充硬止损',q)


def manage_extra(b, row, prev, priority, quote, current):
    t, opening, *_, rate = row
    p = b['position']
    d = p['d']
    reason, ref = '', opening
    hit = d*((prev[3] if d>0 else prev[2])-p['stop']) <= 0
    if p.get('pending'):
        reason,ref = p['pending']
    elif hit:
        reason = '补充硬止损'
        ref = min(prev[1],p['stop']) if d>0 else max(prev[1],p['stop'])
    else:
        if t % H == 0:
            p['best'] = max(p['best'],d*(prev[4]-p['entry']))
            p['trail'] = p['entry']+d*(p['best']-2*p['r'])
            if d*(prev[4]-p['trail']) <= 0:
                reason = '补充跟踪止损'
        if t >= p['due']:
            reason = reason or '补充到期'
        if priority:
            reason = reason or '主策略优先'
    if not hit or quote:
        cost = d*p['qty']*opening*rate
        b['cash'] -= cost
        p['funding'] += cost
    if reason:
        if quote and not current:
            p['pending'] = [reason,ref]
        else:
            core.fill(b,t,ref,ref,reason,quote)


def advance(b,s,row,prev,allow,quote=None,current=True):
    t,opening = row[:2]
    wait = b.pop('wait',None)
    main = s['long'] or (s['short'] and (quote['bid'] if quote else opening)>s['mid'])
    p = b['position']
    if p and p.get('module') == '补充':
        manage_extra(b,row,prev,allow and main,quote,current)
        if b['position']:
            return
    core.advance(b,s,row,prev,allow,quote,current)
    if not allow or b['position'] or b['cash']<=0 or main:
        return
    e = wait or s.get('extra')
    if not e:
        return
    d = e['d']
    if wait:
        if t != e['origin']+Q or d*(prev[4]-e['edge']) <= 0:
            return
    elif e['heavy']:
        b['wait'] = e
        return
    core.fill(b,t,opening,opening,'巨量确认' if wait else '均线收缩突破',
              quote,d,dict(e,module='补充',scale=.25))
    b['position'].update(best=0,due=t+48*H,target=None)

