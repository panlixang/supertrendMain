import copy
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import Response
from eth_api import Command
from test_wave_paper import T, tick, rows, signal
import wave_monitor as monitor
import wave_strategy as w
import wave_paper as api


class Monitor(unittest.TestCase):
    def test_empty_and_legacy(self):
        a=w.initial()
        old=copy.deepcopy(a)
        data=monitor.view(a)
        self.assertEqual(a,old)
        self.assertIsNone(data['monitor']['actual']['costBp'])
        self.assertEqual(data['monitor']['expected'],0)
        self.assertNotIn('observations',a)

    def test_match_and_cost(self):
        a=w.initial()
        for key in ('actual','theory'):
            b=a[key]
            q=tick() if key=='actual' else None
            w.enter(b,signal(),100,q)
            w.close(b,T+w.STEP,100,'测试',q)
        w.enter(a['theory'],dict(signal(),time=T+w.Q),100)
        w.enter(a['actual'],dict(signal(-1),time=T+w.Q),100,tick(T+w.Q))
        z=monitor.view(a)['monitor']
        self.assertEqual([z[k] for k in ('expected','matched','extra','unmatched')],[2,1,1,1])
        self.assertAlmostEqual(z['actual']['slipBp'],100)
        self.assertAlmostEqual(z['theory']['costBp'],5)
        self.assertEqual(z['actual']['side']['多']['n'],1)
        self.assertEqual(z['actual']['side']['空']['n'],0)
        self.assertAlmostEqual(z['actual']['slip'],sum(x['qty'] for x in a['actual']['orders']))

    def test_streak_episodes(self):
        a=w.initial()
        b=a['actual']
        for i in range(6):
            d=1 if i%2 else -1
            w.enter(b,dict(signal(d),time=T+i*w.Q),100)
            w.close(b,T+i*w.Q+w.STEP,100+d*(2 if i==5 else -1),'测试')
        s=monitor.stats(b)
        self.assertEqual(s['worst'],5)
        self.assertEqual(s['reduced'],2)
        self.assertEqual(len(s['episodes']),1)
        ep=s['episodes'][0]
        self.assertEqual(ep['count'],2)
        self.assertEqual(ep['end'],T+5*w.Q+w.STEP)
        self.assertAlmostEqual(sum(x['net'] for x in s['side'].values()),b['cash']-10000)

    def test_intraday_drawdown(self):
        a=w.initial()
        a.update(enabled=True,tick=tick())
        monitor.sample(a)
        a['actual']['cash']=9000
        a['tick']=tick(T+w.STEP)
        monitor.sample(a)
        a['actual']['cash']=11000
        a['tick']=tick(T+2*w.STEP)
        monitor.sample(a)
        state=a['observations']
        self.assertAlmostEqual(state['peaks']['actual']['drawdown'],.1)
        self.assertEqual(state['peaks']['theory']['drawdown'],0)
        self.assertEqual(len(state['days']),1)
        self.assertEqual(state['days'][0][1],11000)
        self.assertEqual(state['peaks']['actual']['longest'],2*w.STEP)
        for i in range(1,740):
            a['tick']=tick(T+i*monitor.DAY)
            monitor.sample(a)
        self.assertEqual(len(state['days']),730)
        self.assertAlmostEqual(state['peaks']['actual']['drawdown'],.1)

    def test_persist_and_reset(self):
        with tempfile.TemporaryDirectory() as folder,patch.object(api,'DB',Path(folder)/'paper.db'),patch.object(api,'now_ms',return_value=T+10):
            api.transaction(lambda a:a.update(tick=tick(),last=T))
            api.transaction(lambda a:api.control(a,Command(action='start',revision=0)))
            api.transaction(lambda a:api.apply(a,rows(),tick(T+1000),0))
            self.assertEqual(api.status(Response())['observations']['maxGap'],1000)
            self.assertNotIn('monitor',api.transaction())
            api.transaction(lambda a:api.control(a,Command(action='stop',revision=1)))
            api.transaction(lambda a:api.control(a,Command(action='reset',revision=2,amount=25000)))
            data=api.status(Response())
            self.assertNotIn('observations',data)
            self.assertEqual(data['initial'],25000)

    def test_funding_and_open_position(self):
        a=w.initial()
        b=a['actual']
        w.enter(b,signal(-1),100)
        w.advance(b,rows()[-1],[T+w.STEP,100,101,99,100,.001],None,False)
        cost=monitor.stats(b)['funding']
        self.assertLess(cost,0)
        self.assertAlmostEqual(monitor.equity(b,98),b['cash']+2*b['position']['qty'])
        w.close(b,T+w.STEP,98,'测试')
        self.assertAlmostEqual(monitor.stats(b)['funding'],cost)

