import tempfile
import unittest
from pathlib import Path
from contextlib import closing
import sqlite3
import spread_paper as s


def book(t, bid, unit='1', qty=5000):
    return dict(symbol='X',ts=t,asks=[[str(round(bid+.0001,6)),str(qty)]],bids=[[str(bid),str(qty)]],
                step=unit,unit=unit,mn=unit,mx='10000',floor='1',ft=t+4000000)


class Spread(unittest.TestCase):
    def setUp(self):
        self.x=s.empty()
        self.frames=[]
        self.now=10000000

    def tick(self,bid=1.009,skew=0,qty=5000):
        self.now+=1000
        f=dict(t=self.now,rows={'X':dict(bn=book(self.now,1),ok=book(self.now-skew,bid,'.1',qty))})
        self.frames.append(f)
        return s.advance(self.x,f)

    def warm(self):
        for i in range(120):
            self.tick(1.0002 if i%2 else 1)
        self.assertEqual(self.tick()[0]['status'],'通过')
        self.assertIsNotNone(self.x['pending'])
        self.assertIsNone(self.x['position'])

    def test_delay(self):
        self.warm()
        self.tick(1)
        self.assertEqual(self.x['skipped'],1)
        self.assertFalse(self.x['position'])

    def test_hourly(self):
        self.now=3*s.stats.HOUR-121500
        self.warm()
        self.tick()
        self.tick(1)
        self.tick(1)
        x=s.empty()
        hours={}
        for f in self.frames:
            s.stats.observe(hours,x,s.advance(x,f))
        r=s.stats.summary(hours)
        self.assertEqual(len(r['hourly']),2)
        self.assertEqual(r['hourly'][1]['signals'],1)
        self.assertEqual(r['hourly'][0]['opened'],1)
        self.assertAlmostEqual(r['routes'][0]['net'],x['net'])
        self.assertEqual(r['delay'],1000)
        self.assertEqual(r['statuses']['预热'],120)
        with closing(sqlite3.connect(':memory:')) as db:
            s.restore(db)
            s.flush(db,s.empty(),self.frames,x,hours)
            self.assertEqual({t:s.unpack(v) for t,v in db.execute('SELECT * FROM hourly')},hours)

    def test_skip_count(self):
        self.warm()
        self.tick(1)
        self.tick(1)
        x=s.empty()
        hours={}
        for f in self.frames:
            s.stats.observe(hours,x,s.advance(x,f))
        r=s.stats.summary(hours)
        self.assertEqual(r['skipped'],1)
        self.assertEqual(sum(r['skips'].values()),1)
        self.assertFalse(r['opened'])

    def test_replay(self):
        self.warm()
        self.tick()
        self.assertTrue(self.x['position'])
        self.tick(1)
        self.assertFalse(self.x['count'])
        self.tick(1.0001)
        self.assertEqual(self.x['count'],1)
        expected=(1-1.0001+1.009-1.0002-.0008*(1+1.0001+1.009+1.0002))*99
        self.assertAlmostEqual(self.x['net'],expected)
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/'test.db'
            with closing(sqlite3.connect(path)) as db:
                s.restore(db)
                s.flush(db,s.empty(),self.frames,self.x)
                self.assertEqual(s.restore(db),self.x)
            self.assertAlmostEqual(s.replay(path)['net'],expected)

    def test_bad_data(self):
        self.assertFalse(self.tick(skew=600))
        self.assertFalse(self.tick(qty=1))
        self.warm()
        self.tick()
        self.tick(skew=800)
        self.assertEqual(self.x['position']['exit'],'盘口中断')
        self.tick(1.03)
        self.assertLess(self.x['net'],0)

    def test_stop(self):
        self.warm()
        self.tick()
        self.tick(1.025)
        self.tick(1.026)
        self.assertEqual(self.x['trades'][0]['exit'],'组合止损')

    def test_sample_integrity(self):
        self.tick()
        f=self.frames[-1]
        self.now+=1000
        self.assertFalse(s.advance(self.x,dict(f,t=self.now)))
        self.assertEqual(self.tick()[0]['samples'],1)
        self.now+=20000
        self.assertEqual(self.tick()[0]['samples'],0)

    def test_settlement(self):
        self.warm()
        f=self.frames[-1]
        for v in f['rows']['X'].values():
            v.update(ts=self.now+1000,ft=self.now+1800000)
        row=s.advance(self.x,dict(f,t=self.now+1000))[0]
        self.assertIn('结算',row['status'])
        self.assertFalse(self.x['position'])

    def test_timeout(self):
        self.warm()
        self.tick()
        self.x['position']['opened']-=1800000
        self.tick()
        self.assertEqual(self.x['position']['exit'],'超时')

    def test_feeds(self):
        for e in ('ok','bg'):
            data=dict(ts='100',bids=[['1','4','0']],asks=[['2','5','0']])
            self.assertEqual(s.decode(e,dict(arg=dict(instId='XYZ'),data=[data]))[1]['ts'],100)
        name,b=s.decode('bn',dict(e='depthUpdate',s='X',T=1,b=[['1','10']],a=[['2','5']]))
        self.assertEqual(name,'X')
        self.assertFalse(s.frame(2000,{'X':{'bn':{'symbol':'X'}}},{'bn:X':b},(1,{}))['rows'])

