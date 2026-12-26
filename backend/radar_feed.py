import time,json,urllib.request as u,concurrent.futures as cf

def ms():return int(time.time()*1000)
bn='https://fapi.binance.com/fapi/v1/'
bg='https://api.bitget.com/api/v2/mix/market/'
ok='https://www.okx.com/api/v5/'
urls=dict(bnSpec=bn+'exchangeInfo',bnRates=bn+'premiumIndex',bnTicker=bn+'ticker/bookTicker',bgSpec=bg+'contracts?productType=USDT-FUTURES',bgRates=bg+'current-fund-rate?productType=USDT-FUTURES',bgTicker=bg+'tickers?productType=USDT-FUTURES',okSpec=ok+'public/instruments?instType=SWAP',okTicker=ok+'market/tickers?instType=SWAP',okRates=ok+'public/funding-rate?instId=ANY')
def get(url):
 with u.urlopen(u.Request(url,headers={'User-Agent':'Supertrend/1.0'}),timeout=9) as r:
  a=json.load(r)
  if isinstance(a,dict) and 'code' in a and str(a['code']) not in ('0','00000'):raise ValueError(a.get('msg'))
  return a.get('data',a) if isinstance(a,dict) else a
from decimal import Decimal as D
import math,datetime,itertools

from collections import defaultdict
H=3600000
def stamp(t):
 return datetime.datetime.fromtimestamp(t/1000,datetime.timezone(datetime.timedelta(hours=8))).strftime('%Y-%m-%d %H:%M:%S')
def quotes(data,now):
 pairs=defaultdict(dict)
 for ex in ['bn','bg','ok']:
  read=lambda k:data[ex+k]
  ident=lambda x:x.get('symbol',x.get('instId'))
  if not all(ex+k in data for k in ['Ticker','Rates','Spec']):continue
  rates={ident(x):x for x in read('Rates')}
  ticks={ident(x):x for x in read('Ticker')}
  specs=read('Spec')
  for s in specs['symbols'] if ex=='bn' else specs:
   sym=ident(s);t=ticks.get(sym);r=rates.get(sym)
   if not t or not r:continue
   try:
    if ex=='bn':
     c=s['baseAsset']
     if sym!=c+'USDT' or s['status']!='TRADING' or s['contractType']!='PERPETUAL' or s['underlyingType']!='COIN' or s['deliveryDate']<now+86400000:continue
     f={x['filterType']:x for x in s['filters']}
     lot=f['MARKET_LOT_SIZE']
     step=max(D(lot['stepSize']),D(f['LOT_SIZE']['stepSize']))
     unit=D(1);mn=D(lot['minQty']);mx=D(lot['maxQty']);floor=D(f['MIN_NOTIONAL']['notional'])
     bid,ask,ts,ft,rate,rt=t['bidPrice'],t['askPrice'],t['time'],r['nextFundingTime'],r['lastFundingRate'],r['time']
    elif ex=='bg':
     c=s['baseCoin']
     if sym!=c+'USDT' or s['symbolStatus']!='normal' or s['isRwa']!='NO' or s['symbolType']!='perpetual':continue
     step=D(s['sizeMultiplier']);unit=D(1);mn=D(s['minTradeNum']);mx=D(s['maxMarketOrderQty']);floor=D(s['minTradeUSDT'])
     bid,ask,ts,ft,rate,rt=t['bidPr'],t['askPr'],t['ts'],r['nextUpdate'],r['fundingRate'],t['ts']
    else:
     c=s['ctValCcy']
     if sym!=c+'-USDT-SWAP' or s['state']!='live' or s['ruleType']!='normal' or s['ctType']!='linear' or s['expTime']:continue
     unit=D(s['ctVal'])*D(s['ctMult'] or 1);step=unit*D(s['lotSz']);mn=unit*D(s['minSz']);mx=unit*D(s['maxMktSz']);floor=D(0)
     bid,ask,ts,ft,rate,rt=t['bidPx'],t['askPx'],t['ts'],r['fundingTime'],r['fundingRate'],r['ts']
    bid,ask=float(bid),float(ask)
    if not (0<bid<=ask and int(ft)>now and abs(now-int(rt))<=90000 and abs(now-int(ts))<=30000 and step>0):continue
    pairs[c][ex]=dict(ex=ex,symbol=sym,unit=unit,step=step,mn=mn,mx=mx,floor=floor,bid=bid,ask=ask,time=int(ts),ft=int(ft),rate=float(rate)*10000)
   except (KeyError,ValueError,ArithmeticError,TypeError):continue
 return pairs
def candidates(pairs,now):
 out=[]
 for coin,row in pairs.items():
  for l,s in itertools.permutations(row.values(),2):
   t=min(l['ft'],s['ft'])
   if abs(l['time']-s['time'])>5000 or max(s['ask']/l['ask'],l['ask']/s['ask'])>1.05:continue
   fund=(s['rate'] if s['ft']==t else 0)-(l['rate'] if l['ft']==t else 0)
   mid=sum(x[k] for x in (l,s) for k in ('ask','bid'))/4
   basis=(s['bid']-l['ask'])/mid*10000
   cross=(l['bid']-s['ask'])/mid*10000
   out.append(dict(coin=coin,long=l['ex'],short=s['ex'],longBp=l['rate'],shortBp=s['rate'],longTime=stamp(l['ft']),shortTime=stamp(s['ft']),settle=t,minutes=round((t-now)/60000,2),fundBp=fund,entryBp=basis,flatBp=fund+basis+cross-32,style='same' if s['ft']==l['ft'] else 'offset'))
 return sorted(out,key=lambda r:-r['flatBp'])
def book(item):
 coin,v=item
 e=v['ex'];s=v['symbol']
 link={'bn':bn+'depth?symbol='+s+'&limit=20','bg':bg+'merge-depth?symbol='+s+'&productType=USDT-FUTURES&precision=scale0&limit=20','ok':ok+'market/books?instId='+s+'&sz=20'}[e]
 b=get(link)
 if e=='ok':b=b[0]
 t=int(b['T'] if e=='bn' else b['ts'])
 return dict(ts=t,asks=b['asks'],bids=b['bids'])
def lot(a,b):
 scale=10**max(0,-a.as_tuple().exponent,-b.as_tuple().exponent)
 return D(math.lcm(int(a*scale),int(b*scale)))/scale
def fill(rows,unit,size):
 cost=D(0);left=size
 for price,q,*_ in rows:
  take=min(left,D(q)*unit)
  cost+=take*D(price);left-=take
  if not left:return float(cost/size)
 raise ValueError('depth')
def calc(r,pairs,books,cap,now):
 c=r['coin'];l,s=[pairs[c][r[k]] for k in ('long','short')]
 a,b=[books[c+'_'+x['ex']] for x in (l,s)]
 if max(abs(now-x['ts']) for x in (a,b))>10000 or abs(a['ts']-b['ts'])>2500:raise ValueError('stale')
 step=lot(l['step'],s['step'])
 price=max(D(x['asks'][0][0]) for x in (a,b))
 q=(D(str(cap))/price//step)*step
 if not q or any(not v['mn']<=q<=v['mx'] for v in (l,s)):raise ValueError('size')
 buy,sell,exitL,exitS=[fill(x[k],v['unit'],q) for x,v,k in [(a,l,'asks'),(b,s,'bids'),(a,l,'bids'),(b,s,'asks')]]
 if q*D(str(buy))>D(str(cap)):
  q-=step
  if not q or any(q<v['mn'] for v in (l,s)):raise ValueError('size')
  buy,sell,exitL,exitS=[fill(x[k],v['unit'],q) for x,v,k in [(a,l,'asks'),(b,s,'bids'),(a,l,'bids'),(b,s,'asks')]]
 if q*D(str(buy))>D(str(cap)) or q*D(str(buy))<l['floor'] or q*D(str(sell))<s['floor']:raise ValueError('notional')
 mid=(buy+sell+exitL+exitS)/4
 if abs(buy/sell-1)>.05:raise ValueError('divergent')
 # Per single-leg notional; unchanged exit book, including both crossings.
 width=(buy-exitL+exitS-sell)/mid*10000
 if width<0:raise ValueError('crossed')
 basis=(sell+exitS-buy-exitL)/(2*mid)*10000
 net=r['fundBp']-width-32

 return dict(**r,qty=float(q),buy=buy,sell=sell,closeLong=exitL,closeShort=exitS,widthBp=width,basisBp=basis,netBp=net,netU=net*mid*float(q)/10000,
   )


