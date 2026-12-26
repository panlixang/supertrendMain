import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import arb_radar
from arb_observe import Tracker
import etf_feed
import spread_paper
import strategy_archive as log
import strategy_storage as storage
import v6_paper


class Archive(unittest.TestCase):
    def test_completed_observations_survive_window(self):
        with closing(sqlite3.connect(':memory:')) as db:
            tracker=Tracker('A5')
            tracker.restore(db)
            tracker.state['active']=[dict(coin='X',long='ok',short='bg',at=100,
                status='通过',decision='',points={})]
            tracker.update(1000000,[],{})
            tracker.save(db,True)
            tracker.update(3000000000,[],{})
            tracker.save(db,True)
            data=db.execute("SELECT data FROM history WHERE kind='observation'").fetchone()
            self.assertEqual(len(json.loads(data[0])['points']),4)

    def test_account_reset_and_rollback(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)/'book'
            def change(a):
                a['audit'] = [{'time':i} for i in range(210,0,-1)]
                for k in ('actual','theory'):
                    a[k]['orders'].insert(0,{'time':10})
            a = v6_paper.transaction(change,path)
            self.assertEqual(len(a['audit']),192)
            v6_paper.transaction(lambda a:v6_paper.control(a,'reset',0,20000),path)
            v6_paper.transaction(change,path)
            with self.assertRaises(ValueError):
                v6_paper.transaction(lambda a:a.update(initial=float('nan')),path)
            with closing(sqlite3.connect(path)) as db:
                counts=dict(db.execute('SELECT kind,count(*) FROM history GROUP BY kind'))
                self.assertEqual(counts['signal'],420)
                self.assertEqual(counts['actual'],2)
                self.assertEqual(counts['theory'],2)
                self.assertEqual(db.execute('SELECT count(*) FROM resets').fetchone()[0],1)
            self.assertEqual(v6_paper.transaction(db=path)['initial'],20000)

    def test_account_switch_backfill(self):
        with closing(sqlite3.connect(':memory:')) as db:
            for name in ('A1','A2','A5'):
                old=dict(orders=[dict(time=n,id=n) for n in range(301)],session='private')
                log.execution(db,name,old,dict(orders=[]))
                log.execution(db,name,{},old)
            self.assertEqual(db.execute('SELECT count(*) FROM history').fetchone()[0],903)
            self.assertFalse(db.execute("SELECT 1 FROM history WHERE data LIKE '%private%'").fetchone())

    def test_trade_windows_and_export(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(storage,'ROOT',Path(temp)):
            path=Path(temp)/'pair-paper.sqlite3'
            with closing(sqlite3.connect(path)) as db, db:
                x=dict(count=0,trades=[])
                for i in range(120):
                    x.update(count=i+1,trades=[{'closed':i}]+x['trades'][:99])
                    log.ledger(db,'A1-okx-1h',x,'trades','count')
                log.ledger(db,'A1-okx-1h',x,'trades','count')
            first=storage.backup(path,1800000000000)
            storage.backup(path,first+43200001)
            for p in storage.copies(path):
                with closing(sqlite3.connect(p)) as db:
                    self.assertEqual(db.execute('SELECT count(*) FROM history').fetchone()[0],120)
            out=Path(temp)/'out'
            storage.export(out)
            lines=(out/'pair-paper.jsonl').read_text(encoding='utf8').splitlines()
            self.assertEqual(len(lines),120)
            self.assertEqual(json.loads(lines[0])['data']['closed'],0)

    def test_monthly_spread_replay(self):
        with closing(sqlite3.connect(':memory:')) as db:
            x=spread_paper.restore(db)
            for i in (1, 800):
                t=i*3600000
                old=dict(x)
                x.update(last=t,events=[dict(signal=t-1,resolved=t)])
                spread_paper.flush(db,old,[dict(t=t,rows={})],x,{t:{}})
            for table in ('hourly','batches','history'):
                self.assertEqual(db.execute('SELECT count(*) FROM '+table).fetchone()[0],2)

    def test_radar_monthly(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(arb_radar,'DB',Path(tmp)/'db'), \
                patch.object(arb_radar,'LATEST',{}):
            for t in (1000000, 3000000000):
                with patch.object(arb_radar,'market',return_value=(dict(at=t,checked=[]),{},{})):
                    arb_radar.cycle()
            with closing(sqlite3.connect(arb_radar.DB)) as db:
                self.assertEqual(db.execute('SELECT count(*) FROM scans').fetchone()[0],2)

    def test_etf_snapshots(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(etf_feed,'DB',Path(temp)/'db'):
            req=SimpleNamespace(headers={})
            snap=etf_feed.Snapshot(symbol='SPY',version='V14-B',started='2026-01-05 12:00',
                money=1000,date='2026-01-07',nav=1005,orders=[])
            for val in (1005,1005,1006):
                snap.nav=val
                etf_feed.archive(snap,req)
            with closing(sqlite3.connect(etf_feed.DB)) as db:
                self.assertEqual(db.execute('SELECT count(*) FROM history').fetchone()[0],2)
