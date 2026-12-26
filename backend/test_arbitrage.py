import unittest
import tempfile
import asyncio
import os
import math
from pathlib import Path
from unittest.mock import patch
import arbitrage as a
import arb_market as m
from structure_venue import D,Halt,Venue


class Arb(unittest.TestCase):
    def test_remote_http_accounts(self):
        token='test-only-admin-token'
        def req(value,origin='http://paper.test'):
            async def receive():
                return dict(type='http.request',body=b'{"name":"A5","action":"balance"}')
            return a.Request(dict(type='http',scheme='http',path='/api/arb/account',
                client=('192.0.2.1',1234),headers=[(b'host',b'paper.test'),(b'origin',origin.encode()),
                (b'content-type',b'application/json'),(b'x-structure-token',value.encode())]),receive)
        with patch.object(a,'command',return_value={'ok':True}) as cmd:
            with patch.dict(os.environ,STRUCTURE_ADMIN_TOKEN=token):
                self.assertIn('A5',a.status(req(token),a.Response()))
                self.assertTrue(asyncio.run(a.update(req(token)))['ok'])
            for configured,value,origin in [(token,'wrong','http://paper.test'),(token,'','http://paper.test'),
                    (token,token,'http://other.test'),('','','http://paper.test'),('short','short','http://paper.test')]:
                with patch.dict(os.environ,STRUCTURE_ADMIN_TOKEN=configured):
                    self.assertRaises(a.HTTPException,a.status,req(value,origin),a.Response())
                    self.assertRaises(a.HTTPException,asyncio.run,a.update(req(value,origin)))
            cmd.assert_called_once()

    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for k,v in dict(DB=Path(tmp.name)/'test.db',KEYS={},RUN=set(),CLAIMS={}).items():
            self.mock(a,k,new=v)
        self.mock(m.urllib.request,'urlopen',side_effect=AssertionError('offline'))
        self.mock(Venue,'account',return_value={'available':5000})
        self.mock(Venue,'spec',return_value=tuple(map(D,['1','.001','.001','.01'])))
        self.pos=self.mock(Venue,'position',return_value=D(0))
        self.send=self.mock(Venue,'send',return_value='order')
        self.fill=self.mock(Venue,'confirm',side_effect=lambda p:dict(price=100,qty=float(p['size']),id='1',time=1))
        self.now=1800000000000
        self.mock(a,'now_ms',return_value=self.now)
        self.mock(m,'now_ms',return_value=self.now)

    def mock(self,obj,k,**kw):
        p=patch.object(obj,k,**kw)
        self.addCleanup(p.stop)
        return p.start()

    def connect(self,n,paper=True):
        key=dict(key='example',secret='private',passphrase='pass')
        x=a.command(n,dict(action='connect',paper=paper,keys=dict(okx=key,bitget=key)))
        self.assertNotIn('private',str(a.read(n)))
        return dict(session=x['session'],action='start',paper=paper,confirm=('模拟' if paper else '实盘')+n)

    def signal(self,n):
        x=dict(quotes=[dict(bid=100,ask=100,at=self.now)]*2,direction=1,side=1,gross=100)
        if n=='A1':
            x.update(end=self.now,beta=1,z=-2.3)
        else:
            x.update(times=[self.now+120000]*2)
        return x

    def test_pair(self):
        times=list(range(0,1210,10))
        x={t:math.exp(5+t/10000) for t in times}
        y={t:v**.8*math.exp(.002*math.sin(t)) for t,v in x.items()}
        y[1200]*=1.004
        p=m.pair(y,x,10,1210)
        self.assertAlmostEqual(p['beta'],.8,delta=.01)
        self.assertGreater(p['z'],2)
        x[1210]=0
        self.assertEqual(m.pair(y,x,10,1210),p)
        del y[0]
        self.assertRaises(Halt,m.pair,y,x,10,1210)

    def test_rates(self):
        rates=[.006,.001]
        times=[self.now+180000]*2
        def feed(ex,coin,key,kind,period):
            i=int(ex=='bitget')
            return (rates[i],times[i]) if kind=='rate' else dict(bid=100,ask=100,at=self.now)
        self.mock(m,'fetch',side_effect=feed)
        scan=lambda:m.scan('A2',m.settings('A2',{}))
        self.assertEqual(scan()['direction'],-1)
        self.assertAlmostEqual(scan()['edge'],9)
        times[0]+=1000
        self.assertEqual(scan()['direction'],0)
        times[0]=times[1]
        rates[0]=.0011
        self.assertEqual(scan()['direction'],0)

    def test_live_guard(self):
        b=self.connect('A1',False)
        self.assertRaises(Halt,a.command,'A1',dict(b,confirm='模拟A1'))
        self.assertRaises(Halt,a.command,'A1',dict(b,paper=True))
        self.assertFalse(a.RUN)
        self.send.assert_not_called()

    def test_collision(self):
        a.command('A1',self.connect('A1'))
        self.assertRaises(Halt,a.command,'A2',self.connect('A2'))

    def test_pair_roundtrip(self):
        self.roundtrip('A1')

    def test_rates_roundtrip(self):
        self.roundtrip('A2')

    def roundtrip(self,n):
        s=self.signal(n)
        self.mock(a,'scan',return_value=s)
        a.command(n,self.connect(n))
        a.step(n)
        self.assertEqual(len(a.read(n)['position']),2)
        self.assertEqual(self.send.call_count,2)
        self.mock(a,'verify')
        s.update(z=0,side=-1)
        a.step(n)
        a.step(n)
        self.assertEqual(self.send.call_count,4)
        self.assertFalse(a.read(n)['position'])
        self.assertEqual(len(a.read(n)['orders']),4)

    def test_timeout(self):
        self.mock(a,'scan',return_value=self.signal('A2'))
        b=self.connect('A2')
        x=a.command('A2',b)
        def send(p):
            if p['d']==-1:raise TimeoutError()
            return '1'
        self.send.side_effect=send
        self.mock(a,'verify')
        self.pos.return_value=D('2.5')
        a.step('A2')
        a.step('A2')
        self.assertEqual(self.send.call_count,3)
        self.assertTrue(self.send.call_args.args[0]['closing'])
        self.assertEqual(len(a.read('A2')['pending']),2)
        self.assertFalse(a.RUN)
        self.assertRaises(Halt,a.command,'A2',dict(b,session=x['session']))

    def test_bad_cap(self):
        self.assertRaises(Halt,m.settings,'A2',dict(cap='nan'))

    def test_independent_stop(self):
        self.mock(a,'scan',return_value=self.signal('A2'))
        a.command('A2',self.connect('A2'))
        a.step('A2')
        self.pos.side_effect=lambda: D(0)
        with patch.object(a,'parallel',return_value=[D(0),D('-2.5')]):
            a.step('A2')
        self.assertFalse(a.RUN)
        self.assertFalse(a.read('A2')['position'])
        self.assertEqual(self.send.call_count,3)
        self.assertTrue(self.send.call_args.args[0]['closing'])
        self.assertEqual(self.send.call_args.args[0]['exchange'],'bitget')

    def test_settlement_no_quote(self):
        scan=self.mock(a,'scan',return_value=self.signal('A2'))
        a.command('A2',self.connect('A2'))
        a.step('A2')
        self.mock(a,'verify')
        self.mock(a,'now_ms',return_value=self.now+151000)
        scan.side_effect=TimeoutError
        a.step('A2')
        self.assertEqual(self.send.call_count,4)
        self.assertFalse(a.read('A2')['position'])
        self.assertFalse(a.read('A2')['error'])

    def test_size(self):
        self.connect('A2')
        x=a.read('A2')
        vs=a.venues(x)
        s=self.signal('A2')
        self.mock(a,'parallel',return_value=[(D('.01'),D('.1'),D('.1'),D('.1')),(D(1),D('.003'),D('.003'),D('.1'))])
        p,q=a.plan(x,vs,s)
        self.assertEqual(D(p['size'])*D(p['unit']),D(q['size'])*D(q['unit']))
        self.assertLessEqual(D(p['size'])*D(p['unit'])*200,500)
