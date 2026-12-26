"""A5 USDT perpetual venues. No fallback from demo to production."""
import hashlib
import hmac
import json
import re
import time
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from urllib.error import HTTPError

from structure_venue import Venue, Halt, check, number, D
from eth_service import now_ms

EXCHANGES={'bn':'binance','bg':'bitget','ok':'okx'}


def valid(coin):
    return isinstance(coin,str) and bool(re.fullmatch('[A-Z0-9]{1,24}',coin))


class Swap(Venue):
    def supports(self,coin):
        return valid(coin)

    def depth(self):
        if self.bg:
            row=self.request('market/merge-depth',dict(self.params,precision='scale0',limit=20))
        else:
            row=self.request('market/books',dict(instId=self.iid,sz=20))[0]
        return dict(ts=int(row['ts']),bids=row['bids'],asks=row['asks'])

    def funding(self):
        if self.bg:
            row=self.request('market/current-fund-rate',self.params)[0]
            check(row['symbol']==self.symbol,'费率品种错误')
            return int(row['nextUpdate']),number(row['fundingRate'])
        row=self.request('public/funding-rate',{'instId':self.iid})[0]
        check(row['instId']==self.iid and abs(int(row['ts'])-now_ms())<90000,'费率品种或时间异常')
        return int(row['fundingTime']),number(row['fundingRate'])

    def contract(self):
        if self.bg:
            x=next(v for v in self.request('market/contracts',self.params) if v['symbol']==self.symbol)
            check(x['baseCoin']==self.coin and x['quoteCoin']=='USDT' and x['symbolStatus']=='normal'
                  and x['symbolType']=='perpetual' and x.get('isRwa','NO')=='NO','Bitget 合约不可用')
            return dict(unit=D(1),step=number(x['sizeMultiplier']),mn=number(x['minTradeNum']),
                        mx=number(x['maxMarketOrderQty']),floor=number(x['minTradeUSDT']),
                        tick=number(x['priceEndStep'])*D(10)**-int(x['pricePlace']))
        x=self.request('public/instruments',{'instType':'SWAP','instId':self.iid})[0]
        check(x['state']=='live' and x['instId']==self.iid and x['ctValCcy']==self.coin
              and x['ctType']=='linear' and not x.get('expTime'),'OKX 合约不可用')
        u=number(x['ctVal'])*number(x.get('ctMult') or 1)
        return dict(unit=u,step=u*number(x['lotSz']),mn=u*number(x['minSz']),
                    mx=u*number(x['maxMktSz']),floor=D(0),tick=number(x['tickSz']))


class Binance:
    def __init__(self,key,coin):
        check(key.exchange=='binance' and type(key.paper) is bool and valid(coin)
              and key.api_key and key.api_secret,'币安配置错误')
        self.key=key
        self.coin=coin
        self.symbol=coin+'USDT'
        self.base='https://demo-fapi.binance.com' if key.paper else 'https://fapi.binance.com'

    def request(self,path,params=None,method='GET',signed=True):
        fields=dict(params or {})
        headers={}
        if signed:
            fields.update(timestamp=now_ms(),recvWindow=5000)
            headers['X-MBX-APIKEY']=self.key.api_key
        data=urlencode(fields)
        if signed:
            data+='&signature='+hmac.new(self.key.api_secret.encode(),data.encode(),hashlib.sha256).hexdigest()
        url=self.base+'/fapi/'+path
        if method=='GET' and data:url+='?'+data
        req=Request(url,method=method,headers=headers,data=None if method=='GET' else data.encode())
        try:
            with urlopen(req,timeout=7) as response:
                return json.load(response)
        except HTTPError as exc:
            try:code=int(json.loads(exc.read())['code'])
            except Exception:code=exc.code
            raise Halt('币安请求未确认 '+path+' '+str(code)) from None
        except Exception:
            raise Halt('币安请求超时或响应异常，请核对账户') from None

    def account(self):
        mode=self.request('v1/positionSide/dual')
        check(mode['dualSidePosition'] is False,'币安请先设置单向持仓')
        row=next(x for x in self.request('v3/balance') if x['asset']=='USDT')
        return dict(equity=float(number(row['balance'])+number(row['crossUnPnl'])),
                    available=float(number(row['availableBalance'])),at=now_ms())

    def position(self):
        args={'symbol':self.symbol}
        check(self.request('v1/openOrders',args)==[],'币安存在挂单')
        rows=self.request('v3/positionRisk',args)
        check(isinstance(rows,list) and len(rows)<=1,'币安持仓异常')
        if not rows:return D(0)
        row=rows[0]
        check(row['symbol']==self.symbol and row['positionSide']=='BOTH','币安持仓模式错误')
        return number(row['positionAmt'])

    def contract(self):
        args={'symbol':self.symbol}
        cfg=self.request('v1/symbolConfig',args)[0]
        check(cfg['symbol']==self.symbol and cfg['marginType'].upper() in ('CROSS','CROSSED'),'币安请设置全仓')
        check(self.request('v1/openAlgoOrders',args)==[],'币安存在条件单')
        x=next(v for v in self.request('v1/exchangeInfo',signed=False)['symbols'] if v['symbol']==self.symbol)
        check(x['baseAsset']==self.coin and x['quoteAsset']=='USDT' and x['status']=='TRADING'
              and x['contractType']=='PERPETUAL','币安合约不可用')
        f={v['filterType']:v for v in x['filters']}
        lot=f['MARKET_LOT_SIZE']
        return dict(unit=D(1),step=max(number(lot['stepSize']),number(f['LOT_SIZE']['stepSize'])),
                    mn=number(lot['minQty']),mx=number(lot['maxQty']),
                    floor=number(f['MIN_NOTIONAL']['notional']),tick=number(f['PRICE_FILTER']['tickSize']))

    def depth(self):
        row=self.request('v1/depth',dict(symbol=self.symbol,limit=20),signed=False)
        return dict(ts=int(row['T']),bids=row['bids'],asks=row['asks'])

    def funding(self):
        row=self.request('v1/premiumIndex',dict(symbol=self.symbol),signed=False)
        check(row['symbol']==self.symbol and abs(int(row['time'])-now_ms())<90000,'币安费率异常')
        return int(row['nextFundingTime']),number(row['lastFundingRate'])

    def send(self,p):
        side='BUY' if (p['d']==1)!=p['closing'] else 'SELL'
        body=dict(symbol=self.symbol,side=side,type='MARKET',quantity=p['size'],positionSide='BOTH',
                  newClientOrderId=p['client'])
        if p['closing']:body['reduceOnly']='true'
        return str(self.request('v1/order',body,'POST')['orderId'])

    def confirm(self,p):
        for _ in range(5):
            row=self.request('v1/order',dict(symbol=self.symbol,origClientOrderId=p['client']))
            if row['status']=='FILLED':
                side='BUY' if (p['d']==1)!=p['closing'] else 'SELL'
                check(row['clientOrderId']==p['client'] and str(row['orderId'])==str(p['id'])
                      and row['symbol']==self.symbol and row['side']==side and number(row['avgPrice'])>0
                      and number(row['executedQty'])==number(p['size']),'币安成交不匹配')
                if not p['closing']:
                    stop=dict(algoType='CONDITIONAL',symbol=self.symbol,side='SELL' if side=='BUY' else 'BUY',
                              type='STOP_MARKET',triggerPrice=p['stop'],quantity=p['size'],reduceOnly='true',
                              workingType='CONTRACT_PRICE',clientAlgoId='SL'+p['client'])
                    ack=self.request('v1/algoOrder',stop,'POST')
                    check(ack.get('algoId') and ack.get('clientAlgoId')==stop['clientAlgoId'],'币安止损未确认')
                return dict(time=int(row['updateTime']),price=float(row['avgPrice']),qty=float(row['executedQty']),
                            id=str(row['orderId']),side=('平' if p['closing'] else '开')+('多' if p['d']==1 else '空'))
            time.sleep(.4)
        raise Halt('币安未确认全部成交')

    def cancel_stop(self,client):
        ack=self.request('v1/algoOrder',dict(clientAlgoId='SL'+client),'DELETE')
        check(str(ack.get('code'))=='200','请核对币安剩余保护单')


def venue(key,coin):
    return Binance(key,coin) if key.exchange=='binance' else Swap(key,coin)
