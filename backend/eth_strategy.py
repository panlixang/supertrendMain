"""ETH-only paper strategy. UTC hourly rows: time, open, high, low, close, volume, funding."""
import bisect
import hashlib
import json
import math
from pathlib import Path

H = 3600000
FEE = .0005
HERE = Path(__file__).resolve().parent
MODEL_PATH = HERE / 'eth-model.json'
if not MODEL_PATH.exists():
    MODEL_PATH = HERE.parent / 'frontend/src/pages/kstructure/eth-model.json'
MODEL = json.loads(MODEL_PATH.read_bytes())
VERSION = MODEL['from'][:10] + '-' + hashlib.sha256(MODEL_PATH.read_bytes()).hexdigest()[:12]


def aggregate(rows, n):
    result = []
    fast = ref = None
    atr = 0
    for j in range(0, len(rows)-n+1, n):
        group = rows[j:j+n]
        close = group[-1][4]
        high = max(x[2] for x in group)
        low = min(x[3] for x in group)
        tr = max(high, ref or close) - min(low, ref or close)
        atr = (13*atr+tr)/14 if j else tr
        old = fast or close
        fast = old + (close-old)*2/21
        result.append((atr, (fast-old)/atr if atr else 0, close > fast > old))
        ref = close
    return result


def signal(rows, i, model=MODEL):
    first = max(0, i-2400)
    past = rows[first+(-rows[first][0]//H)%24:i]
    if len(past) < 1200:
        raise ValueError('不足 50 天预热行情')
    prev = past[-21:-1]
    six = prev[-6:]
    close = past[-1][4]
    hours = aggregate(past, 1)
    atr, slope, up = hours[-1]
    r = hours[-2][0]
    high = max(x[2] for x in prev)
    width = (max(x[2] for x in six)-min(x[3] for x in six))/r
    volume = past[-1][5]/(sum(x[5] for x in prev)/20)
    four, day = (aggregate(past, n)[-1] for n in (4, 24))
    align = int(up)+four[2]+day[2]
    s = dict(time=rows[i][0], close=close, atr=atr, width=width, volume=volume,
             depth=(close-high)/r, align=align,
             ok=width <= 2.5 and close > high+.1*r and volume >= 1.5)
    if not s['ok']:
        return s
    room, gap = 10, None
    highs, lows = [], []
    for j in range(len(past)-3, 1, -1):
        around = past[j-2:j]+past[j+1:j+3]
        if all(x[3] > past[j][3] for x in around):
            lows.append(past[j][3])
            gap = (close-lows[0])/r
        if all(x[2] < past[j][2] for x in around):
            highs.append(past[j][2])
        if j >= len(past)-241 and past[j][2] > close and all(x[2] < past[j][2] for x in around):
            room = min(room, (past[j][2]-close)/r)
        if j < len(past)-241 and min(len(lows),len(highs))>=2:
            break
    ratio = r/past[-2][4]
    rank = sum(x[0]/y[4] <= ratio for x,y in zip(hours[-722:-2], past[-722:-2]))/720
    features = dict(direction=1, compression=1, atrRatio=ratio, speed=(close-past[-4][4])/r,
                    displacement=(close-past[-25][4])/r, slope4=four[1], shock=(close-past[-2][4])/r,
                    room=room, slopeDay=day[1], touches=sum(abs(x[2]-high)<=.2*r for x in prev),
                    volRank=rank, width=width, lowGap=gap, depth=s['depth'], slope1=slope)
    def change(prices):
        return int(prices[0]>prices[1])-int(prices[0]<prices[1]) if len(prices)>1 else 0
    _,o,h,l,*_ = past[-1]
    w = h-l or 1
    path = sum(abs(past[j][4]-past[j-1][4]) for j in range(-25,-1))
    features.update(volume=volume, align=align, upper=(h-max(close,o))/w, lower=(min(close,o)-l)/w,
                    closeLoc=(close-l)/w, body=(close-o)/w, highGap=(highs[0]-close)/r if highs else None,
                    highChange=change(highs), lowChange=change(lows),
                    er=abs(past[-2][4]-past[-26][4])/path if path else 0)
    score = 0
    for node in model['boost']:
        while isinstance(node, dict):
            v = features[model['keys'][node['f']]]
            if v is None or not math.isfinite(v):
                raise ValueError('模型输入不完整')
            node = node['left' if v <= node['threshold'] else 'right']
        score += node[2]*.08
    risk = max(0, min(1, model['avg']+score*model['sd']))
    q = (bisect.bisect_right(model['risks'], risk)/len(model['risks'])
         if len(model['risks'])>=100 else (.75 if risk>model['avg'] else .25))
    base = 1 if align == 3 else .5
    s.update(risk=risk, rank=q, scale=1 if q < .2 else base/2 if q >= .8 else base)
    return s


def book(initial):
    return dict(cash=initial, position=None, orders=[])


def fill(b, s, price, at, reason, reference):
    p = b['position']
    side = -1 if p else 1
    qty = p['qty'] if p else b['cash']*min(1/(price*(1+FEE)), .01/(1.5*s['atr']))*s['scale']
    fee = qty*price*FEE
    order = dict(time=at, signalTime=s['time'], price=price, reference=reference, qty=qty,
                 slippage=side*(price/reference-1)*10000, fee=fee, reason=reason,
                 side='卖出' if p else '买入', model=VERSION)
    b['cash'] -= fee
    if p:
        gross = qty*(price-p['entry'])
        b['cash'] += gross
        order.update(net=gross-p['fee']-fee-p['funding'], funding=p['funding'])
        b['position'] = None
    else:
        order.update(scale=s['scale'], rank=s['rank'])
        b['position'] = dict(entry=price, fee=fee, time=s['time'], qty=qty, atr=s['atr'],
                             stop=price-1.5*s['atr'], funding=0)
    b['orders'].insert(0, order)


def advance(b, s, row, allow, quote=None):
    t, opening, *_, rate = row
    p = b['position']
    if p:
        funding = p['qty']*opening*rate
        p['funding'] += funding
        b['cash'] -= funding
        p['stop'] = max(p['stop'], s['close']-3*p['atr'])
        stopped = s['close'] <= p['stop']
        if stopped or t-p['time'] >= 48*H:
            if quote is None:
                fill(b, s, opening, t, '收盘止损' if stopped else '到期', opening)
            else:
                p.setdefault('pending', dict(time=t, reference=opening, reason='收盘止损' if stopped else '到期'))
    if quote and p and p.get('pending') and quote['hour'] == t:
        pending = p['pending']
        fill(b, pending, quote['bid'], quote['at'], pending['reason'], pending['reference'])
    if allow and not b['position'] and s['ok'] and b['cash'] > 0:
        fill(b, s, quote['ask'] if quote else opening, quote['at'] if quote else t, '放量突破', opening)
