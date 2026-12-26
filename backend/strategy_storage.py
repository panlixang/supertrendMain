"""Local archive health, rotating SQLite backups and offline JSONL export."""
import argparse
import asyncio
import json
import logging
import shutil
import sqlite3
import time
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parent
FILES = {
    'ETH': 'eth-paper', 'V6': 'eth-v6-paper', 'V14': 'eth-v14-paper',
    'BTC': 'btc-tfm-v6a-paper', 'ETF': 'etf-paper', 'K执行': 'structure-exchange',
    'A1/A2': 'pair-paper', 'A5': 'arb-radar', 'A10': 'spread-paper',
    'A11': 'arb-combo', '套利执行': 'arbitrage',
}
ERRORS = {}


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
                         error=ERRORS.get(name,'')))
    return dict(files=rows, free=shutil.disk_usage(ROOT).free)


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
            if name == 'A11' or not path.exists():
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
