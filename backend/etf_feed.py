"""Read-only US ETF daily bars. No broker or order endpoints."""
import json
import hashlib
import sqlite3
from contextlib import closing
from pathlib import Path
from urllib.parse import urlsplit
import math
import time
from datetime import datetime, timezone
from threading import Lock
from typing import Literal
from urllib.request import urlopen, Request
from zoneinfo import ZoneInfo

from fastapi import APIRouter, HTTPException, Response, Request as WebRequest
from pydantic import BaseModel, Field
from strategy_archive import encode, record

router = APIRouter()
DB = Path(__file__).with_name('etf-paper.sqlite3')
_cache = {}
_locks = {k: Lock() for k in ('SPY', 'QQQ')}


class Fill(BaseModel):
    time: int
    side: Literal['买入','卖出']
    price: float
    qty: float
    fee: float
    reason: str = Field(max_length=80)


class Snapshot(BaseModel):
    symbol: Literal['SPY','QQQ']
    version: str = Field(max_length=30)
    started: str = Field(max_length=32)
    money: float = Field(ge=10, le=1e8)
    date: str = Field(max_length=10)
    nav: float
    orders: list[Fill] = Field(max_length=5000)


@router.post('/api/structure/etf/archive')
def archive(body: Snapshot, request: WebRequest):
    origin = request.headers.get('origin')
    if (request.headers.get('sec-fetch-site') not in ('same-origin',None) or
            (origin and urlsplit(origin).netloc.lower()!=request.headers.get('host','').lower())):
        raise HTTPException(403,'请使用同源页面')
    data = body.model_dump()
    try:
        key = hashlib.sha256(encode(data).encode()).hexdigest()
    except ValueError:
        raise HTTPException(422,'数值无效')
    with closing(sqlite3.connect(DB)) as db, db:
        record(db,body.symbol,'snapshot',key,data)
    return {'saved':True}


def normalize(result, symbol, now):
    ny = ZoneInfo('America/New_York')
    today = now.astimezone(ny)
    meta = result['meta']
    if meta['symbol'] != symbol or meta['currency'] != 'USD':
        raise ValueError('instrument')
    q = result['indicators']['quote'][0]
    adj = result['indicators']['adjclose'][0]['adjclose']
    bars = []
    for i, ts in enumerate(result['timestamp']):
        day = datetime.fromtimestamp(ts, ny).date()
        if day > today.date() or day.weekday() >= 5:
            raise ValueError('date')
        if day == today.date() and today.hour < 17:
            continue
        date = day.isoformat()
        if date < '2020-04-01':
            continue
        o, h, low, c = (q[key][i] for key in ('open','high','low','close'))
        if not all(math.isfinite(v) and v > 0 for v in (o,h,low,c,adj[i])):
            raise ValueError('price')
        if not low <= min(o,c) <= max(o,c) <= h:
            raise ValueError('range')
        if bars and (bars[-1][0] >= date or (day - datetime.fromisoformat(bars[-1][0]).date()).days > 5):
            raise ValueError('gap')
        bars.append([date, o*adj[i]/c, h*adj[i]/c, low*adj[i]/c, adj[i]])
    if len(bars) < 60 or bars[0][0] != '2020-04-01':
        raise ValueError('incomplete')
    return {'symbol': symbol, 'bars': bars, 'asOf': today.isoformat()}


def download(symbol):
    for host in ('query1', 'query2'):
        try:
            url = (f'https://{host}.finance.yahoo.com/v8/finance/chart/{symbol}'
                   f'?period1=1585699200&period2={int(time.time())}&interval=1d&events=div%2Csplits&includeAdjustedClose=true')
            with urlopen(Request(url, headers={'User-Agent': 'Mozilla/5.0'}), timeout=7) as res:
                data = json.load(res)['chart']['result'][0]
            return normalize(data, symbol, datetime.now(timezone.utc))
        except Exception:
            if host == 'query2':
                raise


@router.get('/api/structure/etf')
def daily(symbol: Literal['SPY','QQQ'], response: Response):
    response.headers['Cache-Control'] = 'no-store'
    with _locks[symbol]:
        expiry, data = _cache.get(symbol, (0, None))
        if time.monotonic() >= expiry:
            try:
                data = download(symbol)
            except Exception:
                data = None
            _cache[symbol] = (time.monotonic() + (300 if data else 60), data)
        if not data:
            raise HTTPException(503, '美股日线暂不可用，请检查行情源和服务器网络')
        return data
