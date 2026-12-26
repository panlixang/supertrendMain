import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from decimal import Decimal as D
import arbitrage as a
import radar_execution as ex
import radar_venue as rv
import arb_radar as radar


class Fake:
    def __init__(self, test, key):
        self.t=test
        self.key=key
        self.unit=D('.1') if key.exchange=='okx' else D(1)
        self.pos=D(0)
        self.sent=[]

    def account(self):return dict(available=200,equity=200)
    def position(self):return self.pos
    def funding(self):return self.t.end,D('.005') if self.key.exchange=='okx' else D('-.005')
    def contract(self):
        return dict(unit=self.unit,step=self.unit,mn=self.unit,mx=D(2000),floor=D(1),tick=D('.001'))
    def depth(self):
        return dict(ts=self.t.now,bids=[['1','1000']],asks=[['1','1000']])
    def send(self,p):
        self.sent.append(p)
        self.pos+=D(p['size'])*p['d']*(-1 if p['closing'] else 1)
        return p['client']
    def confirm(self,p):
        return dict(id=p['id'],price=1,qty=float(D(p['size'])*self.unit),time=self.t.now)
    def cancel_stop(self,client):self.cancelled=client


class Execution(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.now=10000000
        self.end=self.now+600000
        self.v={}
        def factory(k,c):
            return self.v.setdefault(k.exchange,Fake(self,k))
        for obj,k,v in [(a,'DB',Path(temp.name)/'test.db'),(a,'KEYS',{}),(a,'RUN',set()),
                        (a,'CLAIMS',{}),(a,'now_ms',lambda:self.now),(ex,'venue',factory),
                        (radar,'LATEST',{}),(radar,'EXECUTION_ROUTE',None)]:
            self.enterContext(patch.object(obj,k,v))
        self.b=dict(action='connect',paper=True,cap=100,keys=dict(
            bn=dict(key='key1',secret='private-bn'),ok=dict(key='key2',secret='private-ok',passphrase='pw')))
        self.row=dict(coin='O',long='bn',short='ok',settle=self.end,buy=1,sell=1,
                      status='通过',basisRisk=10,legRisk=10,stress=20)

    def cmd(self,action,**kw):
        return a.command('A5',dict(dict(action=action,paper=True,session=a.read('A5')['session']),**kw))

    def start(self):
        a.command('A5',self.b)
        self.cmd('start',confirm='模拟A5')

    def scan(self,n=3):
        for _ in range(n):
            self.now+=15000
            radar.LATEST=dict(at=self.now,checked=[self.row])
            a.step('A5')
        return a.read('A5')

    def test_cycle(self):
        self.start()
        self.scan(1)
        a.step('A5')
        self.assertFalse(self.scan(1)['position'])
        x=self.scan(1)
        self.assertEqual([p['qty'] for p in x['position']],[100,100],x)
        self.assertEqual(self.v['okx'].pos,-1000)
        self.cmd('stop')
        self.assertIn('A5',a.RUN)
        self.assertAlmostEqual(self.scan(1)['mark']['net'],-.24)
        self.now=self.end+30000
        a.step('A5')
        self.assertNotIn('A5',a.RUN)
        self.assertFalse(a.read('A5')['position'])
        self.assertEqual(self.v['binance'].cancelled,x['position'][0]['client'])
        self.assertNotIn(b'private-',a.DB.read_bytes())

    def test_live(self):
        a.command('A5',dict(self.b,paper=False))
        with self.assertRaises(a.Halt):self.cmd('start',confirm='模拟A5',paper=False)
        with self.assertRaises(a.Halt):self.cmd('start',confirm='实盘A5')
        self.assertFalse(a.RUN)
        self.cmd('start',confirm='实盘A5',paper=False)
        self.assertTrue(all(not k.paper for k in a.KEYS['A5'].values()))

    def test_recovery(self):
        self.start()
        self.assertTrue(self.scan()['position'])
        a.release('A5')
        a.KEYS.clear()
        with self.assertRaises(a.Halt):a.command('A5',dict(self.b,paper=False))
        x=a.command('A5',self.b)
        self.assertFalse(x['running'])
        self.assertFalse(self.cmd('flat',confirm='模拟A5')['position'])

    def test_partial(self):
        self.start()
        with patch.object(self.v['okx'],'send',side_effect=a.Halt('reject')):
            x=self.scan()
        self.assertTrue(x['pending'])
        self.assertEqual(self.v['binance'].pos,0)
        self.assertFalse(a.RUN)
        with self.assertRaises(a.Halt):self.cmd('start',confirm='模拟A5')
        self.assertFalse(self.cmd('clear',confirm='已核对空仓A5')['pending'])

    def test_missing_demo_contract(self):
        self.start()
        with patch.object(self.v['okx'],'contract',side_effect=a.Halt('missing')):
            self.assertIn('missing',self.scan()['note'])
        self.assertFalse(self.v['binance'].sent)

    def test_exclusions(self):
        self.b['coins']=['BTC']
        self.start()
        self.assertFalse(self.scan()['position'])
        self.row.update(coin='BTC',long='bg')
        self.assertFalse(self.scan()['position'])
        self.row.update(long='bn',settle=self.end+500)
        self.assertFalse(self.scan()['position'])

    def test_binance(self):
        for paper,host in [(True,'demo-fapi'),(False,'fapi')]:
            v=rv.Binance(ex.creds.Creds('binance','k','s',paper=paper),'O')
            with patch.object(rv,'urlopen',return_value=io.BytesIO(b'{"orderId":1}')) as http:
                v.send(dict(client='ABC',size='2',d=1,closing=True))
                req=http.call_args.args[0]
                self.assertEqual(req.host,host+'.binance.com')
                self.assertIn(b'reduceOnly=true',req.data)
                self.assertIn(b'signature=',req.data)
        row=dict(status='FILLED',clientOrderId='ABC',orderId=1,symbol='OUSDT',side='BUY',
                 avgPrice='1',executedQty='2',updateTime=100)
        with patch.object(v,'request',side_effect=[row,dict(algoId=3,clientAlgoId='SLABC'),dict(code=200)]) as req:
            v.confirm(dict(client='ABC',id='1',size='2',d=1,closing=False,stop='0.92'))
            self.assertEqual(req.call_args.args[1]['reduceOnly'],'true')
            v.cancel_stop('ABC')
            self.assertEqual(req.call_args.args[-1],'DELETE')

