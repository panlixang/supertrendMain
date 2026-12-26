import tempfile
import sqlite3
import json
from contextlib import closing
import unittest
from decimal import Decimal as D
from pathlib import Path
from unittest.mock import patch

import arb_combo as combo


class Combo(unittest.TestCase):
    def setUp(self):
        self.now = 1800000000000
        self.settle = self.now+600000
        self.state = combo.radar.empty()
        self.pairs = {'BTC': {}}
        self.books = {}
        self.history = {}
        for e, price, rate in [('bn', 100, -5), ('ok', 101, 10), ('bg', 100.5, 3)]:
            self.pairs['BTC'][e] = dict(ex=e, symbol='BTCUSDT', ask=price, bid=price,
                ft=self.settle, time=self.now, rate=rate, unit=D('.01') if e=='ok' else D(1),
                step=D('.01'), mn=D('.01'), mx=D(1000), floor=D(5))
            self.books['BTC_'+e] = dict(ts=self.now, asks=[[str(price),'900000']],
                                          bids=[[str(price),'900000']])
            self.history['BTC',e] = [(100, 5, 200000000)]*30

    def row(self):
        rows = combo.feed.candidates(self.pairs, self.now)
        r = next(x for x in rows if x['long']=='bn' and x['short']=='ok')
        return combo.assess(r, self.pairs, self.books, self.history, self.now)

    def tick(self, missing=False):
        self.now += 15000
        for b in self.books.values():
            b['ts'] = self.now
        snap = dict(at=self.now, checked=[] if missing else [self.row()])
        combo.advance(self.state, snap, self.pairs, {} if missing else self.books)
        return snap

    def enter(self):
        self.tick()
        self.tick()
        self.assertIsNone(self.state['position'])
        self.tick()
        self.assertEqual(self.state['position']['qty'], .99)

    def test_edge_and_offset(self):
        r = self.row()
        self.assertAlmostEqual(r['edge'], 10000/100.5+15-32)
        self.assertEqual(r['status'], '通过')
        self.pairs['BTC']['ok']['ft'] += 30000
        self.assertEqual(self.row()['status'], '两次结算间隔过短')
        self.pairs['BTC']['ok']['ft'] += 3600000
        self.assertEqual(self.row()['fundBp'], 5)
        self.pairs['BTC']['bn']['rate'] = 5
        self.assertNotEqual(self.row()['status'], '通过')

    def test_guardrails(self):
        self.history['BTC','bn'][3] = (100, 85, 200000000)
        self.assertNotEqual(self.row()['status'], '通过')
        self.history['BTC','bn'][3] = (100, 5, 200000000)
        self.books['BTC_ok']['bids'][0][1] = '1000'
        self.assertEqual(self.row()['status'], '流动性不足')
        self.history.clear()
        self.assertNotEqual(self.row()['status'], '通过')
        self.books['BTC_bn']['ts'] -= 15000
        with self.assertRaises(ValueError):
            self.row()

    def test_outage(self):
        self.enter()
        self.now = self.settle
        self.assertTrue(self.tick(True)['warning'])
        self.assertTrue(self.state['position']['uncertain'])
        self.tick()
        self.assertEqual(self.state['closed'][0]['funding'], 0)
        self.assertLess(self.state['pnl'], 0)

    def test_reversal(self):
        self.enter()
        self.pairs['BTC']['ok']['rate'] = -20
        self.tick()
        self.assertEqual(self.state['closed'][0]['reason'], '费差反转或结算异常')

    def test_settlement(self):
        self.enter()
        self.now = self.settle-25000
        self.tick()
        self.tick()
        self.assertAlmostEqual(self.state['pnl'], .99*100.5*(.0015-.0032))

    def test_cycle(self):
        def book(item):
            return self.books['BTC_'+item[1]['ex']]
        with tempfile.TemporaryDirectory() as tmp, patch.object(combo,'DB',Path(tmp)/'db'), \
             patch.object(combo,'LATEST',{}), patch.object(combo.feed,'ms',return_value=self.now), \
             patch.object(combo.feed,'book',book), patch.object(combo,'daily',return_value=self.history['BTC','bn']):
            combo.cycle((self.now,self.pairs))
            self.assertEqual(combo.LATEST['directions'], 6)
            self.assertEqual(len(combo.LATEST['checked']), 3)
            combo.cycle((self.now,{}))
            self.assertEqual(combo.LATEST['checked'], [])

    def test_archive_restart_and_backup(self):
        self.enter()
        self.pairs['BTC']['ok']['rate'] = -20
        self.tick()
        trade = self.state['closed'][0]
        self.state.update(total=100, closed=[trade]*100)
        with tempfile.TemporaryDirectory() as tmp, patch.object(combo,'DB',Path(tmp)/'db'), \
             patch.object(combo,'LATEST',{}), patch.object(combo.feed,'ms',return_value=self.now):
            with closing(sqlite3.connect(combo.DB)) as db, db:
                db.execute('CREATE TABLE paper(id INTEGER PRIMARY KEY, data TEXT)')
                db.execute('INSERT INTO paper VALUES(1,?)',(json.dumps(self.state),))
                db.execute('CREATE TABLE samples(minute INTEGER PRIMARY KEY, data TEXT)')
                db.execute("INSERT INTO samples VALUES(1,'[]')")
            combo.cycle((self.now,{}))
            self.assertEqual(combo.LATEST['savedTrades'],100)
            with closing(sqlite3.connect(str(combo.DB)+'.backup-0')) as db:
                self.assertEqual(db.execute('SELECT count(*) FROM trades').fetchone()[0],100)
            self.state = combo.radar.empty()
            self.pairs['BTC']['ok']['rate'] = 10
            self.enter()
            position = self.state['position']
            saved = combo.LATEST['account']
            saved['position'] = position
            with closing(sqlite3.connect(combo.DB)) as db, db:
                db.execute('UPDATE paper SET data=?',(json.dumps(saved),))
            r = self.row()
            r['fundBp'] = -10
            snap = dict(at=self.now,checked=[r])
            with patch.object(combo,'scan',return_value=(snap,self.pairs,self.books)):
                combo.cycle((self.now,{}))
            combo.LATEST = {}
            combo.cycle((self.now,{}))
            self.assertEqual(len(combo.LATEST['account']['closed']),100)
            self.assertEqual(combo.LATEST['savedTrades'],101)
            self.assertEqual(len(''.join(combo.trade_csv()).splitlines()),102)
            with closing(sqlite3.connect(combo.DB)) as db:
                self.assertEqual(db.execute('SELECT count(*) FROM samples').fetchone()[0],2)

    def test_history_formats(self):
        day = self.now//combo.DAY*combo.DAY
        with patch.object(combo, 'CACHE', {}), patch.object(combo.feed, 'get') as get:
            for e,v in self.pairs['BTC'].items():
                get.return_value = [[day-i*combo.DAY,100,102,99,101,5,60,70,'1'] for i in range(1,91)]
                result = combo.daily(v, self.now)
                self.assertEqual(result[0][2], 60 if e=='bg' else 70)
                self.assertEqual(len(result), 30)
