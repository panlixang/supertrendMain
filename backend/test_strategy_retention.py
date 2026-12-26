import base64
import gzip
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

import strategy_storage as storage
from strategy_archive import record


def ms(date):
    return int(datetime.fromisoformat(date).replace(tzinfo=storage.BEIJING).timestamp()*1000)


class Retention(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)/'demo.sqlite3'
        self.now = ms('2027-04-30 03:00')
        self.cut = ms('2027-01-30 03:00')
        with closing(sqlite3.connect(self.path)) as db, db:
            for table, col in [('scans','at'),('hourly','t'),('batches','t'),('samples','minute')]:
                db.execute(f'CREATE TABLE {table}({col} INTEGER PRIMARY KEY,data BLOB)')
                k=self.cut//(60000 if table=='samples' else 1)
                db.executemany(f'INSERT INTO {table} VALUES(?,?)',[(k-1,b'old'),(k,b'new')])
            for kind in ['trade','signal','fill','position','review','scan','equity','observation']:
                record(db,'A5',kind,'1',{'v':1})
            record(db,'A10','review','1',{})
            db.execute('UPDATE history SET saved=?',(self.cut-1,))
            db.execute('CREATE TABLE paper(id INTEGER PRIMARY KEY,data TEXT)')
            db.execute("INSERT INTO paper VALUES(1,'unchanged')")
        self.first = storage.maintain(self.path,ms('2027-01-31 18:30'))

    def test_calendar_and_restart(self):
        self.assertEqual(self.first['due'],self.now)
        self.assertEqual(storage.maintain(self.path,self.now-1),self.first)
        result=storage.maintain(self.path,self.now)
        self.assertEqual(result['removed'],9)
        self.assertEqual(result['due'],ms('2027-07-30 03:00'))
        self.assertEqual(storage.maintain(self.path,self.now+100000),result)
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute('SELECT data FROM paper').fetchone()[0],'unchanged')
            self.assertEqual(sorted(k for k, in db.execute('SELECT kind FROM history')),['fill','review','signal','trade'])
            for table in ['scans','hourly','batches','samples']:
                self.assertEqual(db.execute(f'SELECT data FROM {table}').fetchall(),[(b'new',)])
        archives=list((self.path.parent/'strategy-archives').glob('*.gz'))
        self.assertEqual(len(archives),5)
        with gzip.open(next(p for p in archives if 'batches' in p.name),'rt') as f:
            self.assertEqual(base64.b64decode(json.loads(f.readline())['data']['zlib_base64']),b'old')

    def test_archive_failure_does_not_prune(self):
        with patch.object(storage.gzip,'open',side_effect=OSError('bad archive')):
            with self.assertRaises(OSError):
                storage.maintain(self.path,self.now)
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM history').fetchone()[0],9)
            self.assertEqual(db.execute('SELECT ran FROM retention').fetchone()[0],0)
        self.assertEqual(storage.maintain(self.path,self.now+300000)['ran'], self.now+300000)

    def test_large_batch(self):
        with closing(sqlite3.connect(self.path)) as db,db:
            db.executemany('INSERT INTO scans VALUES(?,?)',[(i,'x') for i in range(1,301)])
        self.assertEqual(storage.maintain(self.path,self.now)['removed'],309)
