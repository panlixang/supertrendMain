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

    def test_chart(self):
        with patch.object(api,'public',return_value=[[123000,'11','12','10','11']]) as market:
            self.assertEqual(api.candles('BTCUSDT','5m')[0]['time'],123)
            self.assertRaises(HTTPException,api.candles,'INVALID')
            market.assert_called_once()
