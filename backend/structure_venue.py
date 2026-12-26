"""One-way USDT swaps, explicit credentials only. Never retry a write."""
import time
from decimal import Decimal as D, ROUND_DOWN
from urllib.parse import urlencode

import trade
import bitget_trade
import creds
from eth_service import now_ms


class Halt(Exception):
    pass


def check(ok, message):
    if not ok:
        raise Halt(message)


def number(value):
    x = D(str(value))
    check(x.is_finite(), '交易所数字无效')
    return x


def floor_step(value, step):
    return (value / step).to_integral_value(rounding=ROUND_DOWN) * step


class Venue:
    def supports(self, coin):
        return coin in ('ETH', 'BTC')

    def __init__(self, credential, coin):
        check(credential.configured and isinstance(credential.paper, bool), '未配置密钥')
        check(credential.exchange in ('okx', 'bitget') and self.supports(coin), '交易渠道错误')
        self.key = credential
        self.bg = credential.exchange == 'bitget'
        self.symbol = coin + 'USDT'
        self.iid = coin + '-USDT-SWAP'
        self.coin = coin
        self.params = dict(symbol=self.symbol, productType='USDT-FUTURES')

    def request(self, path, params=None, post=False):
        method = 'POST' if post else 'GET'
        with creds.use(self.key):
            if self.bg:
                r = bitget_trade._request(method, '/api/v2/mix/'+path, params, self.key.paper)
            else:
                url = '/api/v5/'+path
                if not post and params:
                    url += '?' + urlencode(params)
                r = trade._request(method, url, params if post else None, self.key.paper)
        code = str(r.get('code'))
        check(code in ('0','00000'), '交易所请求失败 '+path+' · '+(code if code.lstrip('-').isdigit() else '未知'))
        return r['data']

    def account(self):
        if self.bg:
            a = self.request('account/account', dict(self.params, marginCoin='USDT'))
            check(a.get('posMode')=='one_way_mode', 'Bitget 请先设置单向持仓')
            check(a.get('marginMode')=='crossed', 'Bitget 请先设置全仓模式')
            equity, avail = a['accountEquity'], a['available']
        else:
            check(self.request('account/config')[0]['posMode']=='net_mode','OKX 请先设置单向持仓')
            row = self.request('account/balance', {'ccy':'USDT'})[0]
            usdt = next((v for v in row['details'] if v['ccy']=='USDT'), {})
            equity, avail = usdt.get('eq') or 0, usdt.get('availBal') or 0
        return dict(equity=float(number(equity)), available=float(number(avail)), at=now_ms())

    def position(self):
        if self.bg:
            rows = self.request('position/single-position', dict(self.params, marginCoin='USDT'))
            pending = self.request('order/orders-pending', self.params)
            check(isinstance(pending,dict) and 'entrustedList' in pending and
                  not pending['entrustedList'], '存在挂单或无法核对挂单')
        else:
            rows = self.request('account/positions', {'instId':self.iid})
            pending = self.request('trade/orders-pending', {'instId':self.iid,'instType':'SWAP'})
            check(pending==[], '存在挂单或无法核对挂单')
        check(isinstance(rows,list), '持仓响应异常')
        active = []
        for row in rows:
            if self.bg:
                check(row['symbol']==self.symbol, '持仓品种不符')
                size = number(row['total'])
                if size:
                    check(row['posMode']=='one_way_mode' and row['holdSide'] in ('long','short'), '非单向持仓')
                    active.append(abs(size)*(1 if row['holdSide']=='long' else -1))
            else:
                check(row['instId']==self.iid,'持仓品种不符')
                if number(row['pos']):
                    check(row['posSide']=='net' and row['mgnMode']=='cross','持仓模式不符')
                    active.append(number(row['pos']))
        check(len(active)<=1,'存在多个持仓')
        return active[0] if active else D(0)

    def spec(self):
        if self.bg:
            rows = self.request('market/contracts',self.params)
            x = next(v for v in rows if v['symbol']==self.symbol)
            check(x['symbolStatus']=='normal','合约暂停')
            return (D(1),number(x['sizeMultiplier']),number(x['minTradeNum']),
                    number(x['priceEndStep'])*D(10)**-int(x['pricePlace']))
        x = self.request('public/instruments',{'instType':'SWAP','instId':self.iid})[0]
        check(x['state']=='live' and x['instId']==self.iid and x['ctValCcy']==self.coin,'合约规格不符')
        return (number(x['ctVal'])*number(x.get('ctMult') or 1),number(x['lotSz']),
                number(x['minSz']),number(x['tickSz']))

    def plan(self, p, cap):
        unit,step,minimum,tick = self.spec()
        check(min(unit,step,minimum,tick)>0,'交易精度错误')
        ticker = (self.request('market/ticker',self.params)[0] if self.bg else
                  self.request('market/ticker',{'instId':self.iid})[0])
        check(abs(int(ticker['ts'])-now_ms())<=15000,'交易所报价过期')
        price = number(ticker[('askPr' if self.bg else 'askPx') if p['d']==1 else
                              ('bidPr' if self.bg else 'bidPx')])
        check(price>0 and abs(price/number(p['entry'])-1)<=D('.005'),'报价偏差超过 0.5%')
        stop = floor_step(number(p['stop']), tick)
        check(0<stop and (price-stop)*p['d']>0,'已越过止损价')
        if p.get('target'):
            check((number(p['target'])-price)*p['d']>0,'已越过止盈价')
        size = floor_step(min(number(p['qty']),number(cap)/price)/unit,step)
        check(size>=minimum,'预算不足最小下单量，未放大仓位')
        return dict(size=format(size,'f'),unit=str(unit),stop=format(stop,'f'),d=p['d'])

    def send(self, intent):
        closing = intent['closing']
        side = 'buy' if (intent['d']==1) != closing else 'sell'
        oid = intent['client']
        if self.bg:
            body = dict(self.params,marginMode='crossed',marginCoin='USDT',size=intent['size'],
                        side=side,orderType='market',clientOid=oid)
            if closing:
                body['reduceOnly']='YES'
            else:
                body['presetStopLossPrice']=intent['stop']
            result = self.request('order/place-order',body,True)
            return result.get('orderId')
        body = dict(instId=self.iid,tdMode='cross',side=side,ordType='market',
                    sz=intent['size'],posSide='net',clOrdId=oid)
        if closing:
            body['reduceOnly']=True
        else:
            body['attachAlgoOrds']=[dict(slTriggerPx=intent['stop'],slOrdPx='-1',slTriggerPxType='last')]
        result = self.request('trade/order',body,True)[0]
        check(result['sCode']=='0','委托未获确认，请核对交易所')
        return result.get('ordId')

    def confirm(self, intent):
        for _ in range(5):
            if self.bg:
                row = self.request('order/detail', dict(self.params,clientOid=intent['client']))
                status,qty,px = row.get('state') or row.get('status'),row.get('baseVolume') or row.get('accBaseVolume'),row.get('priceAvg')
                oid = row['orderId']
            else:
                row = self.request('trade/order',dict(instId=self.iid,clOrdId=intent['client']))[0]
                status,qty,px,oid = row['state'],row['accFillSz'],row['avgPx'],row['ordId']
            if status=='filled':
                check(number(qty)==number(intent['size']) and number(px)>0,'成交数量或均价异常')
                check(row.get('clientOid' if self.bg else 'clOrdId')==intent['client'],'客户订单号不符')
                check(row.get('symbol' if self.bg else 'instId')==(self.symbol if self.bg else self.iid),'成交品种不符')
                side = 'buy' if (intent['d']==1) != intent['closing'] else 'sell'
                check(row.get('side')==side,'成交方向不符')
                check(not intent.get('id') or str(oid)==str(intent['id']),'订单号不符')
                return dict(time=int(row.get('fillTime') or row['uTime']),price=float(px),
                            qty=float(number(qty)*number(intent['unit'])),id=str(oid),
                            side=('平' if intent['closing'] else '开')+('多' if intent['d']==1 else '空'))
            time.sleep(.4)
        raise Halt('未确认全部成交，请核对交易所')
