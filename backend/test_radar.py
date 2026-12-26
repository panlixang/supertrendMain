import unittest
from decimal import Decimal as D
import arb_radar as a

class Radar(unittest.TestCase):
    def setUp(self):
        self.state=a.empty()
        self.now=1800000000000
        self.t=self.now+600000
        self.v={'O':{e:dict(unit=D(1),step=D(1),mn=D(1),floor=D(5)) for e in ('bn','ok')}}

    def step(self,l=1,s=1,delta=15000,missing=False,rate=100):
        self.now+=delta
        def book(p):return dict(ts=self.now,bids=[[str(p),'200']],asks=[[str(p),'200']])
        b={} if missing else {'O_bn':book(l),'O_ok':book(s)}
        r=dict(coin='O',long='bn',short='ok',buy=l,sell=s,qty=99,settle=self.t,
               status='通过',stress=30,fundBp=rate)
        self.snap=dict(at=self.now,checked=[] if missing else [r])
        a.advance(self.state,self.snap,self.v,b)

    def start(self):
        for _ in range(3):self.step()
        self.assertEqual(self.state['position']['qty'],33)

    def test_common_and_widen(self):
        self.start()
        self.step(1.02,1.02)
        self.assertAlmostEqual(self.state['position']['gross'],0)
        self.step(1,1.03)
        self.assertFalse(self.state['position'])
        self.assertLess(self.state['closed'][0]['net'],0)
        self.assertEqual(self.state['closed'][0]['reason'],'组合亏损达 1%')

    def test_missing(self):
        self.start()
        self.step(missing=True)
        self.assertTrue(self.snap['warning'])
        self.step(delta=700000)
        x=self.state['closed'][0]
        self.assertTrue(x['uncertain'])
        self.assertEqual(x['funding'],0)

    def test_risk(self):
        t=self.now
        h={t-i*60000:1.001**i for i in range(1,62)}
        same=a.risk(h,h,t,15)
        self.assertEqual(same['basisRisk'],10)
        self.assertGreater(same['legRisk'],9)
        self.assertGreater(a.risk(h,dict.fromkeys(h,1),t,15)['basisRisk'],150)
        h.pop(t-60000)
        self.assertRaises(ValueError,a.risk,h,h,t,15)

    def test_settlement(self):
        self.start()
        self.step()
        self.step()
        self.assertEqual(self.state['position']['qty'],99)
        self.step(delta=self.t-self.now-20000)
        self.step(delta=23000)
        self.step(delta=30000)
        self.assertAlmostEqual(self.state['pnl'],.99-396*.0008)
        self.assertEqual(self.state['total'],1)

    def test_break(self):
        self.step()
        self.step()
        self.step(delta=90000)
        self.assertFalse(self.state['position'])
        self.step()
        self.step()
        self.step(rate=-2)
        self.assertEqual(self.state['closed'][0]['reason'],'费率反转')

    def test_reject(self):
        t=self.now
        h={t-i*60000:1 for i in range(1,62)}
        r=dict(coin='O',long='bn',short='ok',settle=self.t,netBp=20,fundBp=60)
        self.assertEqual(a.score(r,{('O','bn'):h,('O','ok'):h},self.now),'波动风险过高')
