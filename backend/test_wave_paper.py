"""Offline only. All persistence in temporary databases."""
import asyncio
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import Request, Response, HTTPException
import v14_paper as eth
import wave_paper as api
import wave_strategy as w
from eth_api import Command

T=500000*3600000


def signal(d=1):
    return dict(long=d==1,short=d==-1,stop=100-d*10,target=100+20*d,
                flags=[],weight=1,time=T)


def tick(t=T):
    return dict(at=t+10,bid=99,ask=101,price=100)


def rows(t=T):
    return [[t+(i-2499)*w.STEP,100,102,98,100,0.] for i in range(2500)]


class Trading(unittest.TestCase):
    def test_streak(self):
        b=w.initial()['theory']
        for i in range(6):
            d=1 if i%2 else -1
            w.enter(b,signal(d),100)
            self.assertEqual(b['position']['weight'],1 if i<4 else .25)
            w.close(b,T,100-d if i<5 else 100+d,'测试')
        self.assertEqual(b['streak'],0)
        w.enter(b,signal(),100)
        self.assertEqual(b['position']['weight'],1)

    def test_bar(self):
        for d in (1,-1):
            b=w.initial()['theory']
            w.enter(b,signal(d),100)
            w.advance(b,[T,100,125,75,100,0],[T+w.STEP,100,101,99,100,.01],None,False)
            self.assertEqual(b['orders'][0]['price'],100-d*10)
            self.assertEqual(b['orders'][0]['funding'],0)
            w.enter(b,signal(d),100)
            w.advance(b,rows()[-1],[T+w.STEP,100,101,99,100,.01],None,False)
            self.assertAlmostEqual(b['position']['funding'],d*b['position']['qty'])

    def test_timing(self):
        self.assertTrue(w.timing([8,3,2,9,2,3]))
        self.assertFalse(w.timing([8,3,2,9,2,4]))
        self.assertFalse(w.timing([0,3,2,9,2,3]))
        self.assertEqual(w.category(10,8,6),'收缩')
        self.assertEqual(w.category(10,15,9),'钻石')

    def test_late_reconnect(self):
        a=w.initial()
        a.update(enabled=True,last=T-w.STEP)
        q=tick(T+120000)
        with patch.object(w,'evaluate',return_value=signal()):
            api.apply(a,rows(),q,0)
            api.apply(a,rows(),q,0)
        self.assertEqual(a['missed'],1)
        self.assertIsNone(a['actual']['position'])
        self.assertEqual(len(a['theory']['orders']),1)
        w.enter(a['actual'],signal(),100,tick())
        data=rows(T+2*w.STEP)
        data[-3][3]=85
        api.apply(a,data,tick(T+2*w.STEP),0)
        self.assertIsNone(a['actual']['position'])
        self.assertEqual(a['actual']['orders'][0]['time'],T+2*w.STEP+10)
        self.assertEqual(a['actual']['streak'],1)
        self.assertEqual(a['theory']['streak'],1)

    def test_quotes(self):
        b=w.initial()['actual']
        w.enter(b,signal(-1),100,tick())
        self.assertEqual(b['position']['entry'],99)
        w.tick(b,dict(tick(),bid=109,ask=111))
        self.assertEqual(b['orders'][0]['price'],111)
        self.assertEqual(b['streak'],1)

    def test_fetch(self):
        def market(path):
            self.assertIn('symbol=BTCUSDT',path)
            if path.startswith('klines'):
                end=T if 'endTime' not in path else int(path.split('endTime=')[1])+1-w.STEP
                return rows(end)[-1000:]
            if path.startswith('fundingRate'):
                return [dict(symbol=w.SYMBOL,fundingTime=T-96*w.STEP*i,fundingRate=.0001)
                        for i in range(99,-1,-1)]
            return dict(symbol=w.SYMBOL,time=T+10,bidPrice=99,askPrice=101)
        with patch.object(api,'public',side_effect=market),patch.object(api,'now_ms',return_value=T+10):
            data,q,_=api.fetch([])
            self.assertEqual(len(data),3000)
            self.assertEqual(data[-1][5],.0001)
            self.assertEqual(q,tick())

    def test_isolation(self):
        req=Request({'type':'http','headers':[]})
        with tempfile.TemporaryDirectory() as folder,patch.object(api,'DB',Path(folder)/'btc.db'),patch.object(eth,'DB',Path(folder)/'eth.db'),patch.object(api,'now_ms',return_value=T+10),patch.object(eth.shared,'now_ms',return_value=T+10):
            for service in (eth,api):
                self.assertFalse(service.status(Response())['enabled'])
                service.transaction(lambda a:a.update(tick=tick(),last=T))
                service.update(Command(action='start',revision=0),req)
            baseline=eth.transaction()
            self.assertTrue(baseline['enabled'] and api.transaction()['enabled'])
            api.transaction(lambda a:w.enter(a['actual'],signal(),100,tick()))
            a=api.update(Command(action='stop',revision=1),req)
            self.assertIsNotNone(a['actual']['position'])
            with self.assertRaises(HTTPException):
                api.update(Command(action='reset',revision=2,amount=12000),req)
            api.update(Command(action='flat',revision=2),req)
            self.assertEqual(api.transaction()['actual']['streak'],1)
            api.update(Command(action='reset',revision=3,amount=12000),req)
            self.assertEqual(api.transaction()['initial'],12000)
            self.assertEqual(eth.transaction(),baseline)
            self.assertNotEqual(api.transaction()['model'],baseline['model'])

    def test_concurrent_workers(self):
        async def check():
            ready=set()
            async def runner(name):
                ready.add(name)
                await asyncio.sleep(0)
            async def btc():
                await runner('btc')
            async def legacy(accounts):
                self.assertEqual(len(accounts),2)
                await runner('eth')
            with patch.object(api,'worker',btc),patch.object(eth.shared,'worker',legacy):
                await eth.worker()
            self.assertEqual(ready,{'eth','btc'})
        asyncio.run(check())

