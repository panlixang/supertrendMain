import unittest
import tempfile
from pathlib import Path
from unittest.mock import patch
from v6_strategy import Q,H,initial,advance,short_tick
from v6_paper import transaction,control,apply

T=H*500000
def signal(t=T,long=False,short=False):
    return dict(time=t,long=long,short=short,r=10,mid=80,scale=1)
def row(t=T,price=100,high=102,low=98,rate=0):
    return [t,price,high,low,price,10,rate]
def quote(t=T):
    return dict(at=t+500,bid=99,ask=101,price=100,firstRate=0)


class Tests(unittest.TestCase):
    def test_early_stop(self):
        b=initial()['theory']
        advance(b,signal(long=True),row(),row(),True)
        advance(b,signal(T+Q),row(T+Q),row(low=92),False)
        self.assertTrue(b['position'])
        advance(b,signal(T+2*Q),row(T+2*Q),row(),False)
        self.assertIsNone(b['position'])
        self.assertEqual(b['orders'][0]['reason'],'30分钟浮亏保护')

    def test_short_priority(self):
        b=initial()['actual']
        advance(b,signal(short=True),row(),row(),True,quote())
        self.assertEqual(b['position']['entry'],99)
        self.assertAlmostEqual(b['position']['qty'],7.5)
        advance(b,signal(T+H,long=True),row(T+H,rate=.001),row(),True,quote(T+H))
        self.assertEqual(b['position']['entry'],101)
        self.assertLess(b['orders'][1]['funding'],0)
        self.assertEqual([o['side'] for o in b['orders']],['开多','平空','开空'])

    def test_trigger(self):
        b=initial()['theory']
        advance(b,signal(short=True),row(),row(),True)
        advance(b,signal(T+Q),row(T+Q),row(high=115,low=78),True)
        self.assertEqual(b['orders'][0]['price'],110)
        a=initial()['actual']
        advance(a,signal(short=True),row(),row(),True,quote())
        short_tick(a,dict(quote(),bid=78,ask=79))
        self.assertGreater(a['orders'][0]['net'],0)

    def test_storage(self):
        with tempfile.TemporaryDirectory() as folder,patch('v6_paper.now_ms',return_value=T+500):
            db=Path(folder)/'sim.sqlite3'
            def begin(a):
                a.update(tick=quote(),last=T)
                control(a,'start',0)
            transaction(begin,db)
            self.assertTrue(transaction(db=db)['enabled'])
            with self.assertRaises(ValueError):
                transaction(lambda a:control(a,'stop',0),db)
            transaction(lambda a:control(a,'stop',1),db)
            transaction(lambda a:control(a,'reset',2,12000),db)
            self.assertEqual(transaction(db=db)['actual']['cash'],12000)

    def test_reconnect(self):
        a=initial()
        a.update(enabled=True,last=T-2*Q)
        rows=[row(T+(j-349)*Q) for j in range(350)]
        with patch('v6_paper.evaluate',side_effect=[signal(T-Q,long=True),signal()]):
            apply(a,[row(T-H)],rows,quote())
            apply(a,[row(T-H)],rows,quote())
        self.assertEqual(len(a['theory']['orders']),1)
        self.assertEqual(a['missed'],1)
        self.assertIsNone(a['actual']['position'])
        self.assertEqual(a['revision'],1)

if __name__=='__main__':
    unittest.main()

