import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch, MagicMock
import laotang_trade as lt


class Strategy(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        for name, val in [('ROOT',Path(folder.name)),('now_ms',lambda: 8*lt.H+5000),
                          ('rush',lambda c,d: False)]:
            p = patch.object(lt,name,val)
            p.start()
            self.addCleanup(p.stop)
        self.bot = lt.Engine()
        self.bot.key = lt.creds.Creds('okx','fake','fake','fake',True)
        self.bot.session = 'test'
        self.v = MagicMock()
        self.v.position.return_value = 0
        self.v.account.return_value = dict(available=500)
        self.v.spec.return_value = (1,lt.number('.01'),lt.number('.01'),.01)
        self.v.plan.side_effect = lambda p,cap: dict(d=p['d'],stop=str(p['stop']),size='1',unit='1')
        self.v.send.return_value = 'order'
        self.v.confirm.side_effect = lambda i: dict(price=self.v.quote.return_value,time=1,id='order')
        self.x = self.bot.rows['ETH'] = lt.fresh()
        self.x.update(enabled=True,levels=dict(at=8*lt.H,lines=[100,95,110,115]),last=105)
        self.bot.running.add('ETH')

    def price(self,px):
        self.v.quote.return_value = px
        self.bot.tick('ETH',self.v)

    def test_locked_target_and_single(self):
        self.price(100)
        self.v.position.return_value = 1
        self.x['levels']['lines'] = [94,91,101,108]
        self.price(102)
        self.assertEqual(self.v.send.call_count,1)
        self.price(103)
        p = self.x['position']
        self.assertEqual(lt.number(p['size']),lt.number('.25'))
        self.assertEqual(p['sl'],96.5)
        self.v.position.return_value = lt.number('.25')
        self.price(105)
        self.price(110)
        self.assertIsNone(self.x['position'])
        self.assertEqual([r['reason'] for r in self.x['orders']],['对侧全平','TP1','开仓'])
        self.assertTrue(self.v.send.call_args.args[0]['closing'])

    def test_short_and_stop(self):
        self.x['config'].update(sl=2,tp=1,share=80)
        self.price(110)
        self.v.position.return_value = -1
        self.price(108)
        self.assertEqual(lt.number(self.x['position']['size']),lt.number('.2'))
        self.v.position.return_value = lt.number('-.2')
        self.price(113)
        self.assertEqual(self.x['orders'][0]['reason'],'止损')

    def test_near_target(self):
        self.x['levels']['lines'][2] = 102
        self.price(100)
        self.v.position.return_value = 1
        self.price(102)
        self.assertIsNone(self.x['position'])
        self.assertEqual(self.v.send.call_count,2)

    def test_pending_locks_restart(self):
        self.v.send.side_effect = TimeoutError()
        with self.assertRaises(TimeoutError):
            self.price(100)
        b = lt.Engine()
        self.assertFalse(b.running)
        self.assertTrue(b.rows['ETH']['pending'])
        with self.assertRaises(lt.Halt):
            b.command(dict(action='save',coin='ETH'))

    def test_independent(self):
        self.bot.rows['BTC'] = lt.fresh()
        self.bot.command(dict(action='save',coin='BTC',cap=20,sl=1,tp=2,share=80))
        self.assertEqual(self.x['config']['sl'],3.5)
        with self.assertRaises(lt.Halt):
            self.bot.command(dict(action='save',coin='ETH',cap=20,sl=2,tp=2,share=80))
        with self.assertRaises(lt.Halt):
            lt.split('1',80,lt.number(1),lt.number(1))

    def test_live_confirmation(self):
        self.bot.running.clear()
        self.bot.key = lt.creds.Creds('bitget','fake','fake','fake',False)
        with self.assertRaises(lt.Halt):
            self.bot.command(dict(session='test',action='start',coin='ETH',confirm='模拟ETH'))

    def test_levels(self):
        at=103*lt.H
        self.assertEqual(lt.slot(at+123),at)
        def candles(url):
            if 'interval=1h' in url:
                return [[at-lt.H,0,0,0,105]]
            return [[(40+i*4)*lt.H,0,101,99,100] for i in range(15)]
        with patch.object(lt,'public',candles):
            levels=lt.levels('SOL',at)
        self.assertAlmostEqual(levels['lines'][0],105-2*2.168101958494936)

    def test_venues(self):
        for ex in ('okx','bitget'):
            for demo in (True,False):
                venue=lt.Swap(lt.creds.Creds(ex,'x','y','z',demo),'SOL')
                venue.request=MagicMock(return_value={'orderId':'1'} if venue.bg else [{'ordId':'1','sCode':'0'}])
                for closing in (True,False):
                    venue.send(dict(closing=closing,d=1,size='1',stop='100',client='LT1'))
                    payload=venue.request.call_args.args[1]
                    self.assertEqual(bool(payload.get('reduceOnly')),closing)
                    self.assertEqual(bool(payload.get('presetStopLossPrice') or payload.get('attachAlgoOrds')),not closing)
