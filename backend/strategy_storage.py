"""Local archive health, rotating SQLite backups and offline JSONL export."""
import argparse
import asyncio
import base64
import calendar
import gzip
import hashlib
import json
import logging
import os
import shutil
import sqlite3
import time
from contextlib import closing
from itertools import islice
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
FILES = {
    'ETH': 'eth-paper', 'V6': 'eth-v6-paper', 'V14': 'eth-v14-paper',
    'BTC': 'btc-tfm-v6a-paper', 'ETF': 'etf-paper', 'K执行': 'structure-exchange',
    'A1/A2': 'pair-paper', 'A5': 'arb-radar', 'A10': 'spread-paper',
    'A11': 'arb-combo', '套利执行': 'arbitrage',
}
ERRORS = {}
MAINTENANCE = {}
CLEANUP_ERRORS = {}
BEIJING = timezone(timedelta(hours=8))
# Only bulky market and research samples expire. Account state, trades,
# reset sequence numbers and order history must never be pruned.
SAMPLES = {
    'history': ("saved < ? AND (kind IN ('scan','position','equity','observation') "
                "OR (kind='review' AND stream IN ('A5','A11')))", 1),
    'samples': ('minute < ?', 60000),
    'scans': ('at < ?', 1),
    'batches': ('t < ?', 1),
    'hourly': ('t < ?', 1),
}


def shift_months(dt, months):
    year, month = divmod(dt.year*12+dt.month-1+months,12)
    return dt.replace(year=year,month=month+1,day=min(dt.day,calendar.monthrange(year,month+1)[1]))


def archive_rows(db, path, table, cutoff):
    predicate, unit = SAMPLES[table]
    limit = cutoff//unit
    last = db.execute(f'SELECT max(rowid) FROM {table}').fetchone()[0]
    if last is None or not db.execute(f'SELECT 1 FROM {table} WHERE {predicate} LIMIT 1',(limit,)).fetchone():
        return 0
    folder = path.parent/'strategy-archives'
    folder.mkdir(exist_ok=True)
    target = folder/f'{path.stem}-{table}-{cutoff}-{time.time_ns()}.jsonl.gz'
    temp = folder/f'{path.stem}-{table}.partial'
    # Read only append-only samples. A10 replay payloads are already zlib compressed.
    cursor = 0
    count = 0
    digest = hashlib.sha256()
    if shutil.disk_usage(folder).free < 256*1024*1024:
        raise OSError('insufficient archive space')
    with temp.open('wb') as raw:
        with gzip.GzipFile(fileobj=raw,mode='wb',compresslevel=3) as out:
            while cursor < last:
                rows = db.execute(f'SELECT rowid AS archive_id,* FROM {table} '
                                  f'WHERE rowid>? AND rowid<=? AND {predicate} '
                                  'ORDER BY rowid LIMIT 128',(cursor,last,limit))
                keys = [d[0] for d in rows.description]
                batch = rows.fetchall()
                if not batch:
                    break
                if shutil.disk_usage(folder).free < 256*1024*1024:
                    raise OSError('insufficient archive space')
                for row in batch:
                    data = dict(zip(keys,row))
                    line = (json.dumps(data,ensure_ascii=False,
                            default=lambda b:dict(zlib_base64=base64.b64encode(b).decode()))+'\n').encode()
                    digest.update(line)
                    out.write(line)
                count += len(batch)
                cursor = batch[-1][0]
        raw.flush()
        os.fsync(raw.fileno())
    check = hashlib.sha256()
    with gzip.open(temp,'rb') as inp:
        for block in iter(lambda:inp.read(1024*1024),b''):
            check.update(block)
    if check.digest()!=digest.digest():
        raise OSError('Quarterly archive verification failed')
    temp.replace(target)
    removed = 0
    # New samples and all mutable account tables are outside the archived range.
    with gzip.open(target,'rt',encoding='utf8') as archived:
        while True:
            batch = [json.loads(line) for line in islice(archived,128)]
            if not batch:
                break
            # Match the exact archived row, even if a key has been reused.
            names = keys[1:]
            sql = f'DELETE FROM {table} WHERE rowid=? AND ' + ' AND '.join(k+' IS ?' for k in names)
            def values(row):
                for key in keys:
                    v = row[key]
                    yield base64.b64decode(v['zlib_base64']) if isinstance(v,dict) else v
            with db:
                removed += db.executemany(sql,[tuple(values(row)) for row in batch]).rowcount
            time.sleep(.01)
    if removed != count:
        raise sqlite3.DatabaseError('Archive row count changed during cleanup')
    return removed


def maintain(path, now):
    current = datetime.fromtimestamp(now/1000,BEIJING)
    with closing(sqlite3.connect(path.resolve().as_uri()+'?mode=rw',uri=True)) as db:
        with db:
            db.execute('CREATE TABLE IF NOT EXISTS retention(id INTEGER PRIMARY KEY, due INTEGER, ran INTEGER, removed INTEGER)')
            first = shift_months(current,3).replace(hour=3,minute=0,second=0,microsecond=0)
            db.execute('INSERT OR IGNORE INTO retention VALUES(1,?,0,0)',(int(first.timestamp()*1000),))
        due,ran,removed = db.execute('SELECT due,ran,removed FROM retention WHERE id=1').fetchone()
        if now>=due:
            cutoff = int(shift_months(current,-3).timestamp()*1000)
            tables = {t for t, in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            removed = sum(archive_rows(db,path,t,cutoff) for t in SAMPLES if t in tables)
            ran = now
            due = int(first.timestamp()*1000)
            with db:
                db.execute('UPDATE retention SET due=?,ran=?,removed=? WHERE id=1',(due,ran,removed))
    return dict(due=due,ran=ran,removed=removed)


def copies(path):
    return [path.with_name(path.name + f'.backup-{i}') for i in range(2)]


def modified(path):
    return int(path.stat().st_mtime*1000) if path.exists() else 0


def status():
    rows = []
    for name, stem in FILES.items():
        path = ROOT / (stem+'.sqlite3')
        rows.append(dict(name=name, size=path.stat().st_size if path.exists() else 0,
                         updated=modified(path), backup=max(map(modified,copies(path))),
                         error=ERRORS.get(name,''),cleanupError=CLEANUP_ERRORS.get(name,''),
                         **MAINTENANCE.get(name,{})))
    archived = sum(p.stat().st_size for p in (ROOT/'strategy-archives').glob('*.jsonl.gz'))
    return dict(files=rows, free=shutil.disk_usage(ROOT).free, archived=archived)


def backup(path, now):
    targets = copies(path)
    last = max(map(modified, targets))
    if last and now-last < 43200000:
        return last
    target = min(targets,key=modified)
    temp = target.with_suffix('.partial')
    if shutil.disk_usage(path.parent).free < path.stat().st_size + 256*1024*1024:
        raise OSError('insufficient free space')
    with closing(sqlite3.connect(path.resolve().as_uri()+'?mode=ro',uri=True)) as src, \
            closing(sqlite3.connect(temp)) as dest:
        src.backup(dest, pages=512)
        if dest.execute('PRAGMA quick_check').fetchone() != ('ok',):
            raise sqlite3.DatabaseError('backup integrity check failed')
    temp.replace(target)
    return modified(target)


async def worker():
    while True:
        for name, stem in FILES.items():
            path = ROOT / (stem+'.sqlite3')
            if not path.exists():
                continue
            now = int(time.time()*1000)
            if now >= MAINTENANCE.get(name,{}).get('due',0):
                try:
                    MAINTENANCE[name] = await asyncio.to_thread(maintain,path,now)
                    CLEANUP_ERRORS.pop(name,None)
                except Exception:
                    CLEANUP_ERRORS[name] = '清理失败，请检查日志'
                    logging.exception('Strategy cleanup failed %s',name)
            if name == 'A11':
                continue  # A11 schedules its own backup after commit.
            try:
                await asyncio.to_thread(backup,path,int(time.time()*1000))
                ERRORS.pop(name,None)
            except (OSError, sqlite3.Error):
                ERRORS[name] = '备份失败，请检查日志'
                logging.exception('Strategy backup failed %s',name)
        await asyncio.sleep(300)


def export(folder, include_samples=False):
    folder.mkdir(parents=True,exist_ok=False)
    for name, stem in FILES.items():
        path = ROOT / (stem+'.sqlite3')
        if not path.exists():
            continue
        with closing(sqlite3.connect(path.as_uri()+'?mode=ro',uri=True)) as db:
            tables = {k for k, in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            with (folder/(stem+'.jsonl')).open('x',encoding='utf8') as out:
                def emit(stream,kind,event,saved,raw):
                    item = dict(strategy=name,stream=stream,kind=kind,event=event,saved=saved,
                                data=json.loads(raw))
                    out.write(json.dumps(item,ensure_ascii=False)+'\n')
                if 'history' in tables:
                    last = 0
                    end = db.execute('SELECT max(rowid) FROM history').fetchone()[0] or 0
                    while last < end:
                        rows = db.execute('SELECT rowid,* FROM history WHERE rowid>? AND rowid<=? ORDER BY rowid LIMIT 500',
                                          (last,end)).fetchall()
                        if not rows:
                            break
                        for last,stream,kind,event,saved,raw in rows:
                            if include_samples or (kind not in ('scan','position','equity') and
                                                   not (kind=='review' and name in ('A5','A11'))):
                                emit(stream,kind,event,saved,raw)
                if 'trades' in tables:
                    for i,data in db.execute('SELECT id,data FROM trades ORDER BY id'):
                        emit(name,'trade',i,None,data)
                if 'resets' in tables:
                    for i,saved,data in db.execute('SELECT * FROM resets'):
                        emit(i-1,'reset',i,saved,data)
                if include_samples and 'samples' in tables:
                    for minute,data in db.execute('SELECT * FROM samples'):
                        emit(name,'sample',minute,minute*60000,data)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--export',type=Path)
    parser.add_argument('--samples',action='store_true')
    args = parser.parse_args()
    if args.export:
        export(args.export,args.samples)
    else:
        print(json.dumps(status(),ensure_ascii=False,indent=2))
