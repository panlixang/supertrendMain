import sqlite3
import unittest
from contextlib import closing
from decimal import Decimal
from arb_observe import Tracker, HOUR


def books(t):
    return {'X':{e:dict(unit='1',ts=t,bids=[['1','500']],asks=[['1.001','500']])
                 for e in ['ok','bn']}}


class TestObservation(unittest.TestCase):
    def setUp(self):
        self.t=100*HOUR
        self.r=dict(coin='X',long='ok',short='bn',status='通过',qty=90,buy=1,sell=1.01,edge=22)
        self.a=Tracker('A10')

    def test_fixed_quantity_cost_and_delay(self):
        a,t,r=self.a,self.t,self.r
        first=a.update(t,[r],books(t),signal=dict(r,signal=t))
        ev=dict(r,signal=t,outcome='放弃')
        later=a.update(t+1024,[dict(r,status='偏离不足',spread=45,z=1)],books(t+1024),event=ev)
        self.assertFalse(first['recent'][0]['points'])
        p=later['recent'][0]
        self.assertEqual(p['decision'],'放弃')
        point=p['points']['1']
        self.assertEqual(point['status'],'偏离不足')
        self.assertAlmostEqual(point['net'],90*(.009-4.011*.0008))
        self.assertEqual(point['ms'],1024)
        self.assertEqual(p['high'],p['low'])
        a.update(t+3000,[r],books(t+3000))
        self.assertEqual(a.view()['groups']['通过']['count'],1)

    def test_missing_and_rollover(self):
        t,a=self.t,self.a
        a.update(t,[self.r],books(t))
        a.update(t+1000,[],books(t))
        bad=books(t+1400)
        bad['X']['ok']['bids']=[['1','1']]
        a.update(t+1400,[],bad)
        v=a.update(t+3000,[],books(t+3000))
        self.assertIsNone(v['recent'][0]['points']['1'])
        self.assertEqual(v['groups']['通过']['points']['1']['miss'],1)
        self.assertEqual(v['groups']['通过']['points']['3']['checked'],0)
        self.assertFalse(a.update(t+72*HOUR,[],{})['groups'])

    def test_resume(self):
        with closing(sqlite3.connect(':memory:')) as db:
            a,t=self.a,self.t
            a.restore(db)
            a.update(t,[self.r],books(t))
            a.save(db,True)
            b=Tracker('A10')
            b.restore(db)
            v=b.update(t+3000,[],books(t+3000))
            self.assertIn('3',v['recent'][0]['points'])
            self.assertEqual(v['groups']['通过']['count'],1)

    def test_radar_excludes_projected_funding(self):
        a,t=Tracker('A5'),self.t
        r=dict(self.r,status='净空间不足',netBp=-12,minutes=15,fundBp=25)
        def tick(dt):
            g=books(t+dt)['X']
            return a.update(t+dt,[r],{'X_'+k:v for k,v in g.items()},
                            {'X':{e:dict(unit=Decimal(1)) for e in g}})
        tick(0)
        v=tick(39000)
        self.assertEqual(v['steps'],[30,60,300,900])
        self.assertAlmostEqual(v['recent'][0]['points']['30']['net'],90*(.009-4.011*.0008))
        self.assertEqual(v['groups']['净空间不足']['count'],1)

