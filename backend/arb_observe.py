"""Passive observation of public books only. No order or account dependencies."""
import json
import logging
import zlib
from copy import deepcopy
from decimal import Decimal as D

from radar_feed import fill
from strategy_archive import record

HOUR = 3600000


class Tracker:
    def __init__(self, name):
        self.fast = name == 'A10'
        self.steps = [1, 3, 10, 30, 60, 300, 900] if self.fast else [30, 60, 300, 900]
        self.grace = 1500 if self.fast else 29999
        self.state = dict(active=[], recent=[], hours={}, cooldown={}, last=0)
        self.saved = 0
        self.completed = []
        self.warning = ''

    def restore(self, db):
        try:
            db.execute('CREATE TABLE IF NOT EXISTS observation(id INTEGER PRIMARY KEY,data BLOB)')
            row = db.execute('SELECT data FROM observation WHERE id=1').fetchone()
            if row:
                self.state = json.loads(zlib.decompress(row[0]))
                self.completed.extend(p for p in self.state['recent'] if len(p['points'])==len(self.steps))
                ident=lambda p:(p['at'],p['coin'],p['long'],p['short'])
                active={ident(p):p for p in self.state['active']}
                self.state['recent']=[active.get(ident(p),p) for p in self.state['recent']]
        except Exception:
            self.warning = '观察记录读取失败'
            logging.exception('observation restore')

    def save(self, db, force=False):
        t = self.state['last']
        if self.warning == '观察记录读取失败':
            return
        if not force and t-self.saved < 15000:
            return
        try:
            payload = zlib.compress(json.dumps(self.state,allow_nan=False,separators=(',',':')).encode(),1)
            with db:
                for p in self.completed:
                    record(db,'A10' if self.fast else 'A5','observation',
                           (p['at'],p['coin'],p['long'],p['short']),p)
                db.execute('INSERT OR REPLACE INTO observation VALUES(1,?)',(payload,))
            self.completed.clear()
            self.saved = t
            if self.warning == '观察记录保存失败':
                self.warning = ''
        except Exception:
            self.warning = '观察记录保存失败'
            logging.exception('observation save')

    def bucket(self, p):
        hour = str(p['at']//HOUR)
        return self.state['hours'].setdefault(hour,{}).setdefault(p['status'],dict(count=0,points={}))

    def candidate(self, r):
        if r['status']=='通过':
            return True
        if self.fast:
            return (r['status'] in ('价差不足','偏离不足','扣费空间不足')
                    and r['spread']>=30 and r['z']>=2)
        return (r['status'] in ('净空间不足','波动风险过高') and 2<=r['minutes']<=30
                and r['fundBp']>0 and r['netBp']>=-20)

    def price(self, p, t, books, units):
        c,l,s = p['coin'],p['long'],p['short']
        if self.fast:
            a,b = books[c][l],books[c][s]
            u,v = D(a['unit']),D(b['unit'])
        else:
            a,b = books[c+'_'+l],books[c+'_'+s]
            u,v = units[c][l]['unit'],units[c][s]['unit']
        if [str(u),str(v)] != p['units']:
            raise ValueError('changed contract')
        times = [a['ts'],b['ts']]
        if (min(times)<=p['at'] or abs(times[0]-times[1])>(500 if self.fast else 2500)
                or max(times)>t or t-min(times)>(1500 if self.fast else 10000)):
            raise ValueError('timestamp')
        q = D(str(p['qty']))
        x,y = fill(a['bids'],u,q),fill(b['asks'],v,q)
        gross = (x-p['buy']+p['sell']-y)*p['qty']
        return gross-(x+y+p['buy']+p['sell'])*p['qty']*.0008

    def sample(self, p, t, books, units, current):
        age = t-p['at']
        try:
            net = self.price(p,t,books,units) if age<=900000+self.grace else None
        except (ArithmeticError,KeyError,IndexError,ValueError,TypeError):
            net = None
        if net is not None and age<=60000:
            p['low'] = min(p.get('low',net),net)
            p['high'] = max(p.get('high',net),net)
        for sec in self.steps:
            k = str(sec)
            lag = age-sec*1000
            if k in p['points'] or lag<0:
                continue
            if lag<=self.grace and net is None:
                continue
            valid = lag<=self.grace
            point = None
            agg = self.bucket(p)['points'].setdefault(k,dict(n=0,miss=0,win=0,sum=0,checked=0,passed=0))
            if valid:
                row = current.get((p['coin'],p['long'],p['short']))
                point = dict(ms=age,net=net,status=row['status'] if row else None)
                agg['n']+=1
                agg['sum']+=net
                agg['win']+=int(net>0)
                agg['checked']+=int(row is not None)
                agg['passed']+=int(point['status']=='通过')
            else:
                agg['miss']+=1
            p['points'][k]=point

    def update(self, t, rows, books, units=None, signal=None, event=None):
        try:
            self.observe(t,rows,books,units,signal,event)
            return self.view()
        except Exception:
            logging.exception('opportunity monitoring only')
            return dict(warning='观察统计暂不可用')

    def observe(self, t, rows, books, units, signal, event):
        d = self.state
        if t<=d['last']:
            return
        d['last']=t
        route=lambda r:(r['coin'],r['long'],r['short'])
        current={route(r):r for r in rows}
        for p in d['active']:
            if event and event['signal']==p['at'] and route(event)==route(p):
                p['decision']=event['outcome']
            elif p['decision']=='等待复核' and t-p['at']>3000:
                p['decision']='缺少复核结果'
            self.sample(p,t,books,units,current)
            if len(p['points'])==len(self.steps):
                self.completed.append(p)
        d['active']=[p for p in d['active'] if len(p['points'])<len(self.steps)]
        d['hours']={k:v for k,v in d['hours'].items() if int(k)>t//HOUR-72}
        d['cooldown']={k:v for k,v in d['cooldown'].items() if v>t}
        d['recent']=[p for p in d['recent'] if p['at']//HOUR>t//HOUR-72]
        for r in rows:
            if not self.candidate(r):
                continue
            c,l,s=route(r)
            key='|'.join([c,l,s,r['status']])
            selected=signal and signal['signal']==t and route(signal)==route(r)
            if key in d['cooldown'] and not selected:
                continue
            specs=books[c] if self.fast else units[c]
            p={k:r[k] for k in ('coin','long','short','status','qty','buy','sell')}
            p.update(at=t,units=[str(specs[e]['unit']) for e in (l,s)],points={},
                     edge=r['edge' if self.fast else 'netBp'],fund=r.get('fundBp'),
                     decision='等待复核' if selected else '')
            self.bucket(p)['count']+=1
            d['cooldown'][key]=t+60000
            d['active'].append(p)
            d['recent'].insert(0,p)
            del d['recent'][50:]

    def view(self):
        d=self.state
        totals={}
        for h in d['hours'].values():
            for status,row in h.items():
                group=totals.setdefault(status,dict(count=0,points={}))
                group['count']+=row['count']
                for sec,values in row['points'].items():
                    dst=group['points'].setdefault(sec,{})
                    for k,v in values.items():
                        dst[k]=dst.get(k,0)+v
        return dict(steps=self.steps,groups=totals,active=len(d['active']),
                    recent=deepcopy(d['recent']),warning=self.warning)
