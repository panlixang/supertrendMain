"""Offline only. No keys, exchange connections or application databases."""
import os
import unittest
import tempfile
from pathlib import Path
from unittest.mock import patch
from fastapi import HTTPException
from starlette.requests import Request
import structure_exchange as api
from structure_venue import Venue, Halt, creds, D


class Exchange(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for key,value in [('DB',Path(tmp.name)/'temp.db'),('KEYS',{}),('ARMED',set()),('CACHE',{}),('CHECKED',{})]:
            p=patch.object(api,key,value)
            p.start()
            self.addCleanup(p.stop)
        net=patch('urllib.request.urlopen',side_effect=AssertionError('offline only'))
        net.start()
        self.addCleanup(net.stop)

    def key(self,exchange='okx',paper=True):
        return creds.Creds(exchange,'example','private','password',paper)

    def test_auth(self):
        def request(headers):
            return Request(dict(type='http',scheme='https',path='/',headers=[(k.encode(),v.encode()) for k,v in headers.items()],
                                client=('10.0.0.3',4000),server=('test',443),query_string=b''))
        token='testing-local-token'
        with patch.dict(os.environ,STRUCTURE_ADMIN_TOKEN=token):
            self.assertRaises(HTTPException,api.authorize,request({}))
            api.authorize(request({'x-structure-token':token}))
            self.assertRaises(HTTPException,api.authorize,request({'x-structure-token':token,'sec-fetch-site':'cross-site'}))

    def test_remote_http_structure_only(self):
        token='testing-local-token'
        def req(value,origin='http://test:8000'):
            return Request(dict(type='http',scheme='http',path='/api/structure/account',
                headers=[(b'host',b'test:8000'),(b'origin',origin.encode()),(b'x-structure-token',value.encode())],
                client=('10.0.0.3',4000),server=('test',8000),query_string=b''))
        with patch.dict(os.environ,STRUCTURE_ADMIN_TOKEN=token):
            self.assertRaises(HTTPException,api.authorize,req(token))
            self.assertIn('v14',api.status(req(token),api.Response()))
            for r in [req(''),req('incorrect'),req(token,'http://other')]:
                self.assertRaises(HTTPException,api.status,r,api.Response())
        with patch.dict(os.environ,STRUCTURE_ADMIN_TOKEN=''):
            self.assertRaises(HTTPException,api.status,req(''),api.Response())

    def test_routing(self):
        for ex in ['okx','bitget']:
            for sim in [True,False]:
                v=Venue(self.key(ex,sim),'BTC')
                def call(method,path,body,paper):
                    self.assertIs(creds.current(),v.key)
                    self.assertIs(paper,sim)
                    return dict(code='0',data=[dict(sCode='0',ordId='1')] if ex=='okx' else dict(orderId='1'))
                with patch(('trade' if ex=='okx' else 'bitget_trade')+'._request',side_effect=call) as m:
                    for d in [1,-1]:
                        for close in [True,False]:
                            self.assertEqual(v.send(dict(client='KS1',d=d,closing=close,stop='50',size='1')),'1')
                            b=m.call_args.args[2]
                            self.assertEqual(b['side'],'sell' if (d==1)==close else 'buy')
                            self.assertEqual(bool(b.get('reduceOnly')),close)
                            self.assertEqual('presetStopLossPrice' in b or 'attachAlgoOrds' in b,not close)
                self.assertIsNone(creds.current())

    def test_size(self):
        v=Venue(self.key(),'BTC')
        with patch.object(v,'request',return_value=[dict(ts=api.now_ms(),askPx='100000')]),patch.object(v,'spec',return_value=tuple(map(D,['.01','.01','.01','.1']))):
            p=dict(entry=100000,d=1,qty=.1,stop=98000)
            self.assertEqual(v.plan(p,105)['size'],'0.10')
            self.assertRaises(Halt,v.plan,p,5)

    def test_lifecycle(self):
        state={}
        connect=dict(action='connect',name='wave',paper=False,exchange='okx',api_key='example',api_secret='private',passphrase='password')
        with patch.object(Venue,'account',return_value=dict(available=1000)),patch.object(Venue,'position',return_value=D(0)):
            api.command(state,connect)
            self.assertNotIn('private',str(api.view(state)))
            self.assertNotIn('password',str(api.read()))
            b=dict(action='start',name='wave',paper=False,exchange='okx',session=state['wave']['session'],cap=100)
            self.assertRaises(Halt,api.command,state,b)
            self.assertRaises(Halt,api.command,state,dict(b,paper=True,confirm='模拟BTC'))
            api.command(state,dict(b,confirm='实盘BTC'))
            b['session']=state['wave']['session']
            self.assertIn('wave',api.ARMED)
            self.assertRaises(Halt,api.command,state,connect)
            api.command(state,dict(b,action='stop'))
            self.assertFalse(api.ARMED)
            api.command(state,dict(b,action='disconnect'))
            self.assertFalse(api.KEYS)

    def test_unknown_no_replay(self):
        v=Venue(self.key(),'ETH')
        api.ARMED.add('v14')
        x=dict(api.fresh(),enabled=True,cap=100,paper=True,exchange='okx')
        state={'v14':x}
        p=dict(d=1,time=api.now_ms())
        with patch.object(v,'position',return_value=D(0)),patch.object(v,'account',return_value=dict(available=500)),patch.object(v,'plan',return_value=dict(d=1,size='1',unit='.1')),patch.object(v,'send',side_effect=TimeoutError) as send:
            self.assertRaises(TimeoutError,api.execute,state,'v14',v,'entry',p)
            self.assertTrue(api.read()['v14']['pending'])
            self.assertRaises(Halt,api.execute,api.read(),'v14',v,'entry',p)
            send.assert_called_once()
            self.assertFalse(x['orders'])

    def test_partial(self):
        v=Venue(self.key(),'ETH')
        with patch.object(v,'request',return_value=[dict(state='filled',accFillSz='1',avgPx='100',ordId='1')]):
            self.assertRaises(Halt,v.confirm,dict(client='KS1',size='2'))

    def test_match_fill(self):
        order=dict(client='KS1',size='2',d=-1,closing=True,unit='.01',id='7')
        for exchange in ('okx','bitget'):
            v=Venue(self.key(exchange),'BTC')
            if v.bg:
                data=dict(symbol=v.symbol,clientOid='KS1',state='filled',accBaseVolume='2',priceAvg='100',orderId='7')
            else:
                data=dict(instId=v.iid,clOrdId='KS1',state='filled',accFillSz='2',avgPx='100',ordId='7')
            data.update(uTime='100000',side='buy')
            with patch.object(v,'request',return_value=data if v.bg else [data]):
                self.assertEqual(v.confirm(order)['side'],'平空')
                for field in ('side','symbol' if v.bg else 'instId','clientOid' if v.bg else 'clOrdId'):
                    with patch.dict(data,{field:'wrong'}):
                        self.assertRaises(Halt,v.confirm,order)

    def test_chart(self):
        with patch.object(api,'public',return_value=[[123000,'11','12','10','11']]) as market:
            self.assertEqual(api.candles('BTCUSDT','5m')[0]['time'],123)
            self.assertRaises(HTTPException,api.candles,'INVALID')
            market.assert_called_once()

    def test_strategy_roundtrips(self):
        # Run the real account/exit logic with deterministic signals and mocked fills.
        from contextlib import ExitStack
        t=1800000000000
        q=dict(at=t+10,bid=99.9,ask=100.1,price=100,firstRate=0)
        for name,mod in [('wave',api.wave_strategy),('v14',api.v14_strategy)]:
            key=self.key()
            api.KEYS[name]=key
            api.ARMED.add(name)
            x=dict(api.fresh(),engine=mod.initial(100),cap=100,enabled=True,
                   fingerprint=api.fingerprint(key),started=t-10,exchange='okx',paper=True)
            api.save({name:x})
            with ExitStack() as stack:
                def mock(obj,attr,**kwargs):
                    return stack.enter_context(patch.object(obj,attr,**kwargs))
                mock(api,'now_ms',return_value=t+10)
                mock(Venue,'position',side_effect=[D(0),D(1 if name=='wave' else -1)])
                mock(Venue,'account',return_value=dict(available=500))
                mock(Venue,'plan',side_effect=lambda p,cap:dict(d=p['d'],size='1',unit='0.01',stop=str(p['stop'])))
                send=mock(Venue,'send',return_value='1')
                mock(Venue,'confirm',side_effect=lambda intent:dict(time=t+10,price=100,qty=.01,id='1',side='平仓' if intent['closing'] else '开仓'))
                if name=='wave':
                    rows=[[t+(i-2400)*300000,100,101,99,100,0] for i in range(2401)]
                    mock(api.wave_paper,'fetch',return_value=(rows,q,0))
                    mock(api.wave_paper,'quote',side_effect=[q,dict(q,at=t+100,bid=121,ask=122,price=121.5)])
                    mock(mod,'evaluate',return_value=dict(time=t,long=True,short=False,stop=90,target=120,flags=[],weight=1))
                else:
                    rows=[[t+(i-400)*900000,100,101,99,100,10,0] for i in range(401)]
                    mock(api.v6_paper,'fetch',return_value=([[t]],rows,q))
                    mock(api.v6_paper,'quote',side_effect=[q,dict(q,at=t+100,bid=75,ask=76,price=75.5)])
                    mock(mod,'evaluate',return_value=dict(time=t,long=False,short=True,mid=80,r=10,flags=[]))
                api.step(name)
                api.step(name)
                self.assertEqual(send.call_count,1,api.read()[name]['error'])
                self.assertIsNotNone(api.read()[name]['position'])
                api.step(name)
                final=api.read()[name]
                self.assertEqual(send.call_count,2,final['error'])
                self.assertFalse(final['position'])
                self.assertEqual(len(final['orders']),2)
