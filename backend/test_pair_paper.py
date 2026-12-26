import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path
import pair_paper as p


def signal(t=100000,d=1,pair=False):
    q=[dict(coin='ETH' if pair else 'BTC',exchange='okx',bid=100,ask=100),
       dict(coin='BTC',exchange='okx' if pair else 'bitget',bid=100,ask=100)]
    return dict(at=t,direction=d,side=d,quotes=q,rates=[-.002,.003],gross=25,
                end=90000,z=-2.2,beta=1.5,times=[200000]*2)


class TestLocal(unittest.TestCase):
    def setUp(self):
        self.x=p.fresh('A2',p.settings('A2',{}),1)

    def test_pair(self):
        x=p.fresh('A1',p.settings('A1',{}),1)
        p.advance(x,signal(pair=True))
        self.assertEqual([l['qty'] for l in x['position']['legs']],[2,3])
        s=signal(105000,0,True)
        s.update(z=0)
        s['quotes'][0]['bid']=102
        p.advance(x,s)
        self.assertAlmostEqual(x['net'],4-1004*.0008)
        self.assertEqual(x['trades'][0]['reason'],'价差回归')
        p.advance(x,signal(110000,pair=True))
        self.assertFalse(x['position'])

    def test_funding(self):
        x=self.x
        p.advance(x,signal())
        self.assertAlmostEqual(x['mark']['net'],-.8)
        p.advance(x,dict(signal(190000),direction=0))
        after=signal(201000,-1)
        after.update(times=[400000]*2,rates=[.05,-.05])
        p.advance(x,after)
        self.assertAlmostEqual(x['mark']['net'],.45)
        p.advance(x,dict(after,at=230000))
        self.assertEqual(x['count'],1)
        self.assertAlmostEqual(x['net'],.45)
        self.assertFalse(x['position'])

    def test_reverse(self):
        p.advance(self.x,signal())
        p.advance(self.x,signal(120000,-1))
        self.assertFalse(self.x['position'])
        self.assertAlmostEqual(self.x['net'],-.8)
        p.advance(self.x,signal(140000))
        self.assertFalse(self.x['position'])

    def test_gap(self):
        p.advance(self.x,signal())
        p.advance(self.x,signal(240000))
        self.assertEqual(self.x['missing'],1)
        self.assertAlmostEqual(self.x['net'],-.8)

    def test_stop(self):
        p.advance(self.x,signal())
        s=signal(110000)
        s['quotes'][0]['bid']=95
        p.advance(self.x,s)
        self.assertEqual(self.x['trades'][0]['reason'],'组合止损')

    def test_disk(self):
        self.assertEqual(len(set(p.key(*item) for item in p.PRESETS)),8)
        with tempfile.TemporaryDirectory() as d,patch.object(p,'DB',Path(d)/'test.db'):
            with patch.object(p,'scan',side_effect=[signal(),OSError(),signal(110000,-1)]) as scan:
                n,c=p.PRESETS[-2]
                x=p.step(n,c)
                scan.assert_called_once_with(n,c)
                y=p.step(n,c)
                self.assertTrue(y['error'])
                self.assertEqual(x['position'],y['position'])
                self.assertEqual(p.step(n,c)['count'],1)

