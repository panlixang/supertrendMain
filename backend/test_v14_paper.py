"""Offline tests only. Never open the application database or a network socket."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import Request, Response

import v14_strategy as strategy
import v14_paper as api
from eth_api import Command
from v6_paper import apply, control
from v14_strategy import initial, advance, short_tick, H, Q

T = H*500000


def row(t=T, op=100, hi=102, lo=98, close=100):
    return [t,op,hi,lo,close,10,0]


def quote(t=T):
    return dict(at=t+100,bid=99,ask=101,price=100,firstRate=0)


def signal(t=T, **kw):
    return dict(dict(time=t,long=False,short=False,mid=80,r=10,scale=1,flags=[]),**kw)


def setup(d=1, heavy=False, weak=False):
    return dict(d=d,r=10,heavy=heavy,edge=100,origin=T,
                flags=['推进不足'] if weak else [])


class PaperTests(unittest.TestCase):
    def test_primary_cut_once(self):
        for d,qty in [(1,5),(-1,3.75)]:
            b=initial()['theory']
            s=signal(long=d>0,short=d<0,flags=['突破过深','放量衰竭'])
            advance(b,s,row(),row(),True)
            self.assertAlmostEqual(b['position']['qty'],qty)

    def test_wait_breakout(self):
        for d in (-1,1):
            for move in (-1,0,1):
                b=initial()['theory']
                advance(b,signal(extra=setup(d,True,True)),row(),row(),True)
                self.assertIsNone(b['position'])
                advance(b,signal(T+Q),row(T+Q),row(close=100+d*move),True)
                self.assertNotIn('wait',b)
                if move>0:
                    self.assertEqual(b['position']['qty'],1.25)
                    self.assertEqual(b['position']['due'],T+Q+48*H)
                    self.assertEqual(b['orders'][0]['origin'],T)
                else:
                    self.assertIsNone(b['position'])

    def test_priority(self):
        for heavy in (True,False):
            b=initial()['theory']
            advance(b,signal(extra=setup(1,heavy)),row(),row(),True)
            advance(b,signal(T+Q,short=True),row(T+Q),row(close=101),True)
            self.assertEqual(b['position']['module'],'主策略')
            self.assertEqual(len(b['orders']),1 if heavy else 3)
            self.assertNotIn('wait',b)

    def test_gap_and_tick(self):
        for d in (1,-1):
            b=initial()['theory']
            advance(b,signal(extra=setup(d)),row(),row(),True)
            gap=100-d*15
            advance(b,signal(T+Q),row(T+Q),row(op=gap,hi=120,lo=80),False)
            self.assertEqual(b['orders'][0]['price'],gap)
            b=initial()['actual']
            advance(b,signal(extra=setup(d)),row(),row(),True,quote())
            short_tick(b,dict(quote(),bid=gap-1,ask=gap+1))
            self.assertEqual(b['orders'][0]['price'],gap-d)
            self.assertIsNone(b['position'])

    def test_trail(self):
        b=initial()['theory']
        advance(b,signal(extra=setup(-1)),row(),row(),True)
        advance(b,signal(T+H),row(T+H),row(lo=70,close=70),False)
        self.assertEqual(b['position']['trail'],90)
        advance(b,signal(T+2*H),row(T+2*H),row(lo=89,close=90),False)
        self.assertEqual(b['orders'][0]['reason'],'补充跟踪止损')

    def test_mature_events_only(self):
        hours=[row(T+(k-1200)*H) for k in range(1200)]
        for k in (500,600,700,800,900,1180):
            hours[k]=row(hi=104,close=103)
        hours[1138]=row(hi=110,close=110)
        hours[1199]=row(hi=115,close=115)
        s=signal(volume=3)
        e=strategy.supplement(hours,1200,[10]*1200,s)
        self.assertEqual(e['events'],6)
        self.assertEqual(e['flags'],['推进不足'])
        self.assertTrue(e['heavy'])

    def test_late_and_duplicate(self):
        a=initial()
        a.update(last=T-Q,enabled=True)
        rows=[row(T+(j-349)*Q) for j in range(350)]
        q=dict(quote(),at=T+120000)
        with patch.object(strategy,'evaluate',return_value=signal(extra=setup())):
            apply(a,[row()],rows,q,strategy)
            apply(a,[row()],rows,q,strategy)
        self.assertEqual(len(a['theory']['orders']),1)
        self.assertFalse(a['actual']['orders'])
        self.assertEqual(a['missed'],1)

    def test_api(self):
        req=Request({'type':'http','headers':[]})
        with tempfile.TemporaryDirectory() as folder, patch.object(api,'DB',Path(folder)/'tmp.db'), patch('v6_paper.now_ms',return_value=T+100):
            a=api.status(Response())
            self.assertFalse(a['enabled'])
            self.assertTrue(a['model'].startswith('V14-A-'))
            api.transaction(lambda a:a.update(tick=quote(),last=T))
            api.update(Command(action='start',revision=0),req)
            api.transaction(lambda a:a['actual'].update(wait=setup(1,True)))
            a=api.update(Command(action='stop',revision=1),req)
            self.assertNotIn('wait',a['actual'])
            a=api.update(Command(action='reset',revision=2,amount=20000),req)
            self.assertEqual(a['actual']['cash'],20000)
            self.assertEqual(a['model'],strategy.VERSION)

