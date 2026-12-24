import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from eth_service import apply, control, initial, transaction
from eth_strategy import H, HERE, MODEL_PATH, signal, advance, book

ROWS = json.loads(MODEL_PATH.with_name('eth-demo.json').read_bytes())
REF = json.loads((HERE/'eth-reference.json').read_bytes())
I = next(i for i,x in enumerate(ROWS) if x[0]==REF[0][0])


def quote(i, delay=2000):
    t, o = ROWS[i][:2]
    return dict(at=t+delay, hour=t, bid=o-.1, ask=o+.1, price=o)


class TestPaper(unittest.TestCase):
    def test_reference(self):
        b = book(10000)
        for i in range(2400,len(ROWS)):
            if not b['position'] and ROWS[i-1][4]<=max(x[2] for x in ROWS[i-21:i-1]):
                continue
            advance(b,signal(ROWS,i),ROWS[i],True)
        orders = b['orders'][::-1]
        self.assertEqual(len(orders),2*len(REF))
        balance = 10000
        for n,(start,end,ret,rank,scale) in enumerate(REF):
            buy,sell = orders[2*n:2*n+2]
            self.assertEqual([buy['time'], sell['time'],buy['scale']],[start,end,scale])
            self.assertAlmostEqual(buy['rank'],rank)
            self.assertAlmostEqual(sell['net']/balance,ret)
            balance+=sell['net']
        self.assertAlmostEqual(balance,9576.684851495553)

    def armed(self):
        a=initial()
        apply(a,ROWS[:I],quote(I-1))
        with patch('eth_service.now_ms',return_value=quote(I-1)['at']):
            control(a,'start',a['revision'])
        return a

    def test_prices_and_restart(self):
        a=self.armed()
        with tempfile.TemporaryDirectory() as tmp:
            db=Path(tmp)/'paper.db'
            transaction(lambda s:s.update(a),db)
            for _ in range(2):
                transaction(lambda s:apply(s,ROWS[:I+1],quote(I)),db)
            a=transaction(db=db)
            self.assertEqual(len(a['actual']['orders']),1)
            self.assertGreater(a['actual']['orders'][0]['slippage'],0)
            self.assertEqual(a['theory']['position']['entry'],ROWS[I][1])
            with self.assertRaises(ValueError):
                control(a,'reset',a['revision'],5000)
            with self.assertRaises(ValueError):
                control(a,'stop',a['revision']-1)
            control(a,'stop',a['revision'])
            apply(a,ROWS[:I+14],quote(I+13))
            self.assertIsNone(a['actual']['position'])
            self.assertEqual(a['actual']['orders'][0]['price'],quote(I+13)['bid'])
            self.assertEqual(a['actual']['orders'][0]['signalTime'],REF[0][1])

    def test_late_signal(self):
        a=self.armed()
        apply(a,ROWS[:I+1],quote(I,150000))
        self.assertEqual(a['missed'],1)
        self.assertIsNone(a['actual']['position'])
        self.assertTrue(a['theory']['position'])
        with patch('eth_service.now_ms',return_value=quote(I,150000)['at']):
            control(a,'flat',a['revision'])
        self.assertFalse(a['enabled'])
        self.assertIsNone(a['theory']['position'])

if __name__=='__main__':
    unittest.main()