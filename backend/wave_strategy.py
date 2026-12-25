"""BTC TFM-V6-A. All timestamps are UTC ms. Rows: time, open, high, low, close, rate."""
from eth_strategy import FEE, book

STEP = 300000
Q = 3*STEP
VERSION = 'TFM-V6-A-1'
SYMBOL = 'BTCUSDT'


def initial(amount=10000):
    return dict(model=VERSION, symbol=SYMBOL, enabled=False, initial=amount,
                actual=dict(book(amount), streak=0), theory=dict(book(amount), streak=0),
                revision=0, last=0, tick=None, signal=None, missed=0, audit=[], error='')


def turns(rows):
    """Return confirmed extrema as (price, candle index, confirmation index)."""
    d, price, bar = 1, rows[0][2], 0
    out = []
    for i in range(1,len(rows)):
        x = rows[i]
        v = x[2 if d>0 else 3]
        if d*(v-price)>0:
            price,bar = v,i
        if d*(x[4]-rows[i-1][3 if d>0 else 2]) >= 0:
            continue
        out.append((price,bar,i))
        d = -d
        price,bar = x[2 if d>0 else 3],i
    return out,d


def compare(a,b):
    return 1 if a>b*1.15 else -1 if b>a*1.15 else 0


def category(a,b,c):
    r,s = compare(b,a),compare(c,b)
    if not r and not s:
        return '同级'
    if r*s<0:
        return '钻石' if r>0 else 'X'
    return '扩张' if r+s>0 else '收缩'


def reduction(stack):
    if len(stack)<7:
        return
    d = 1 if stack[-2][0]>stack[-1][0] else -1
    p = [d*x[0] for x in stack[-9:][::-1]]
    def valid(n):
        return len(p)>=n+2 and p[0]>p[n+1] and all(p[j]>p[j+2] for j in range(1,n))
    if not valid(5):
        return
    c,b,u = p[3]-p[2],p[5]-p[4],p[1]-p[0]
    s,z = compare(c,b),compare(u,c)
    if valid(7):
        a = p[7]-p[6]
        r,kind = compare(b,a),category(a,b,c)
        if kind!='同级':
            if z<0 or (kind=='钻石' and z>0 and not compare(u,b)):
                return
            if not r or not s:
                return 5,2 if not r else 0,'非标准'+kind+'七'
            return 7,0,kind+'七'
    if not s and not z:
        return 5,0,'同级五'


def main_form(points):
    stack = []
    for i,x in enumerate(points[-64:]):
        stack.append((x[0],i,'单段'))
        while True:
            op = reduction(stack)
            if not op:
                break
            n,skip,form = op
            j = len(stack)-2-skip
            stack[j-n+1:j+1] = [(*stack[j][:2],form)]
    if len(stack)>6 and stack[-6][1]==stack[-1][1]-5:
        return stack[-6][2]
    return '内部'


def timing(lengths):
    if min(lengths)<=0:
        return False
    _,a,b,c,d,e = lengths
    return ((a==b and d!=c and e in (c,d)) or (a==c and b!=d and e in (b,d))
            or (a==d and e in (b,c)) or (b==c and a!=d and e in (a,d))
            or (b==d and e in (a,c)) or (c==d and e in (a,b)))


def ordered(w,five):
    for (v,k,_),(u,j,_) in zip(w,w[1:]):
        if k!=j:
            continue
        part = five[3*j:3*j+3]
        first = [i for i,x in enumerate(part) if x[3 if u>v else 2]==v]
        second = [i for i,x in enumerate(part) if x[2 if u>v else 3]==u]
        if len(first)!=1 or len(second)!=1 or first[0]>=second[0]:
            return False
    return True


def evaluate(rows,t):
    """Only rows strictly before t. The live candle never confirms a signal."""
    five = rows[(-rows[0][0]//STEP)%3:]
    if not five or t%Q or len(five)%3 or five[-1][0]+STEP!=t:
        raise ValueError('浪形周期未对齐')
    bars = []
    for i in range(0,len(five),3):
        part = five[i:i+3]
        bars.append((part[0][0],part[0][1],max(x[2] for x in part),
                     min(x[3] for x in part),part[2][4]))
    pts,d = turns(bars)
    s = dict(time=t, long=False, short=False, flags=[], status='等待 E 点')
    if len(pts)<64:
        raise ValueError('浪形转折预热不足')
    if pts[-1][2]!=len(bars)-1:
        return s
    w = pts[-8:]
    prior,base,top,*legs = [v*d for v,_,_ in w]
    if not (top>prior and min(legs)>base and max(legs)<top and legs[-1]<d*bars[-1][4]<top):
        return s
    if not ordered(w,five):
        return dict(s,status='同柱顺序未确认')
    micro,side = turns(five)
    if len(micro)<10 or side!=d:
        return dict(s,status='5 分钟方向不符')
    p = [v*d for v,_,_ in pts[-12:]]
    outer = category(p[0]-p[1],p[2]-p[3],p[4]-p[5])
    form = main_form(pts)
    lengths = [y[1]-x[1] for x,y in zip(w[1:],w[2:])]
    if outer=='收缩':
        s['flags'].append('外收缩')
    if '扩张七' in form:
        s['flags'].append('扩张七')
    if timing(lengths):
        s['flags'].append('周期命中')
    return dict(s,long=d==1,short=d==-1,status='E 点确认',outer=outer,form=form,
                legs=[x[0] for x in w[-5:]],lengths=lengths,stop=d*base,
                target=d*(legs[-1]+(top-base)),weight=.5**len(s['flags']))


def enter(b,s,opening,q=None):
    d = 1 if s['long'] else -1
    price = (q['ask'] if d>0 else q['bid']) if q else opening
    if b['position'] or b['cash']<=0 or not (s['long'] or s['short']):
        return
    if any(d*(v-s['stop'])<=0 or d*(s['target']-v)<=0 for v in (opening,price)):
        return
    weight = s['weight']*(.25 if b['streak']>=4 else 1)
    qty = b['cash']*weight*min(.01/abs(price-s['stop']),1/(price*(1+FEE)))
    fee = price*qty*FEE
    b['cash'] -= fee
    meta = dict(qty=qty,weight=weight,flags=s['flags'],before=b['streak'])
    b['position'] = dict(**meta,time=s['time'],entry=price,d=d,stop=s['stop'],
                         target=s['target'],fee=fee,funding=0)
    b['orders'].insert(0,dict(**meta,time=q['at'] if q else s['time'],signalTime=s['time'],
        price=price,side='开多' if d>0 else '开空',reason='E 点确认',fee=fee,
        slippage=d*(price/opening-1)*10000))


def close(b,t,reference,why,q=None):
    p = b['position']
    d,qty = p['d'],p['qty']
    price = (q['bid'] if d>0 else q['ask']) if q else reference
    gross = d*qty*(price-p['entry'])
    fee = price*qty*FEE
    net = gross-fee-p['fee']-p['funding']
    b['cash'] += gross-fee
    b['streak'] = b['streak']+1 if net<0 else 0
    b['orders'].insert(0,dict(time=q['at'] if q else t,signalTime=t,price=price,
        qty=qty,fee=fee,funding=p['funding'],net=net,side='平多' if d>0 else '平空',
        slippage=-d*(price/reference-1)*10000,reason=why,weight=p['weight'],
        flags=p['flags'],before=p['before']))
    b['position'] = None


def tick(b,q):
    p = b['position']
    if not p:
        return
    d = p['d']
    px = q['bid'] if d>0 else q['ask']
    if d*(px-p['stop'])<=0:
        close(b,q['at'],p['stop'],'盘口止损',q)
    elif d*(px-p['target'])>=0:
        close(b,q['at'],p['target'],'盘口止盈',q)


def advance(b,prev,row,s,allow,q=None,current=True):
    t,opening = row[:2]
    p = b['position']
    if p:
        d,stop,target = p['d'],p['stop'],p['target']
        _,op,h,l,*_ = prev
        reason,ref = p.get('pending',('',0))
        if not reason:
            if d*(op-stop)<=0:
                reason,ref = '跳空止损',op
            elif d*(op-target)>=0:
                reason,ref = '等幅止盈',target
            elif d*((l if d>0 else h)-stop)<=0:
                reason,ref = '结构止损',stop
            elif d*((h if d>0 else l)-target)>=0:
                reason,ref = '等幅止盈',target
        if not reason or q:
            cost = d*p['qty']*opening*row[5]
            b['cash'] -= cost
            p['funding'] += cost
        if reason:
            if q and not current:
                p['pending'] = [reason,ref]
            else:
                close(b,t,ref,reason,q)
    if allow and s and not b['position']:
        enter(b,s,opening,q)

