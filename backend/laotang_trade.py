"""Single-process Lao Tang USDT swaps. Only order intents and fills go to disk."""
import asyncio
import json
import math
import os
import re
import secrets
import threading
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request, Response

import creds
from eth_service import now_ms, public
from structure_exchange import authorize, fingerprint
from structure_venue import Venue, Halt, check, floor_step, number

router = APIRouter(prefix='/api/laotang')
ROOT = Path(__file__).resolve().parent / 'laotang-runtime'
H = 3600000
COEFS = (-2.168101958494936, -5.271976713416245, 1.4185057775425627, 4.6234670947672925)
NAMES = ('第一支撑', '第二支撑', '第一压力', '第二压力')


def coin_ok(coin):
    return isinstance(coin, str) and re.fullmatch('[A-Z0-9]{1,18}', coin) and not coin.endswith('USDT')


class Swap(Venue):
    def supports(self, coin):
        return bool(coin_ok(coin))

    def quote(self):
        row = self.request('market/ticker', self.params if self.bg else {'instId': self.iid})[0]
        check(abs(now_ms()-int(row['ts'])) < 15000, '交易所报价过期')
        px = float(number(row['lastPr' if self.bg else 'last']))
        check(px > 0, '报价无效')
        return px


def slot(ms):
    hour = (ms // H + 8) % 24
    return (ms // H - hour + max(h for h in (0, 8, 12, 15, 16, 20) if h <= hour)) * H


def levels(coin, at):
    # Equal to levels.js estimates + models.js original volatility, using closed candles.
    end = at // (4*H) * (4*H)
    def closed(interval, until, step, count):
        rows = public(f'klines?symbol={coin}USDT&interval={interval}&limit={count}&endTime={until-1}')
        check(len(rows) == count and all(int(r[0]) == until-(count-i)*step for i,r in enumerate(rows)),
              '币安永续历史不足或断线')
        return rows
    bars = closed('4h', end, 4*H, 15)
    base = float(closed('1h', at, H, 1)[0][4])
    v = sum(max(float(r[2]), float(prev[4])) - min(float(r[3]), float(prev[4]))
            for prev,r in zip(bars, bars[1:])) / 14
    lines = [base + k*v for k in COEFS]
    check(v > 0 and all(math.isfinite(x) and x > 0 for x in lines), '波幅或支压无效')
    return dict(at=at, base=base, lines=lines)


def rush(coin, d):
    rows = public(f'klines?symbol={coin}USDT&interval=1m&limit=2')
    check(len(rows)==2 and all(int(r[0]) == (now_ms()//60000+i-1)*60000 for i,r in enumerate(rows)),
          '分钟行情未就绪')
    return any(d*(float(r[3 if d==1 else 2])/float(r[1])-1) <= -.03 for r in rows)


def trend_snapshot(coin, at):
    def closed(interval, step, count):
        end = at // step * step
        rows = public(f'klines?symbol={coin}USDT&interval={interval}&limit={count}&endTime={end-1}')
        check(len(rows)==count and all(int(r[0])==end-(count-i)*step for i,r in enumerate(rows)),
              '趋势验证行情不足或断线')
        return rows

    bars = closed('4h', 4*H, 250)
    short = closed('15m', H//4, 4)
    closes = [float(number(r[4])) for r in bars]
    check(min(closes)>0, '收盘价无效')
    ma30 = sum(closes[-30:])/30
    ma250 = sum(closes)/250
    ranges = [max(float(r[2]),prev)-min(float(r[3]),prev)
              for prev,r in zip(closes,bars[1:])]
    vol = [sum(ranges[i-14:i])/14/closes[i] for i in range(81,250)]
    # 当前值之前需要168个样本，含最新值一共169个。
    rank = sum(v < vol[-1] for v in vol[:-1])/168
    direction = 1 if ma30>ma250 else -1 if ma30<ma250 else 0
    candles = [float(number(r[4]))-float(number(r[1])) for r in short]
    return dict(at=at//(H//4)*(H//4), ma30=ma30, ma250=ma250, rank=rank,
                direction=direction, down=all(v<0 for v in candles), up=all(v>0 for v in candles))


def blocked(snapshot, d):
    if snapshot['direction']!=d:
        return '4小时均线方向不符'
    if snapshot['rank']>=.5:
        return '波动分位达到50%或以上'
    if snapshot['down' if d==1 else 'up']:
        return '连续四阴' if d==1 else '连续四阳'
    return ''


def settings(body):
    mode = body.get('strategy','split')
    check(mode in ('split','trail4'), '未知策略')
    if mode=='trail4':
        cap = body.get('cap')
        check(type(cap) in (int,float) and 1<=cap<=1000000, '请设置有效金额')
        result = dict(strategy=mode,cap=cap)
        for k, default in [('sl',3.5),('tp',1.5),('giveback',30)]:
            value = body.get(k,default)
            check(type(value) in (float,int) and .01<=value<=99, '验证方案比例须在0.01至99之间')
            result[k] = value
        return result
    out = {}
    for k, low, high in [('cap', 1, 1000000), ('sl', .01, 99), ('tp', .01, 99), ('share', 1, 99)]:
        v = body.get(k)
        check(type(v) in (float,int) and low <= v <= high, f'{k} 超出范围 {low} – {high}')
        out[k] = v
    return out


def split(size, share, step, minimum):
    part = floor_step(number(size)*number(share)/100, step)
    check(part >= minimum and number(size)-part >= minimum, '分批后不足合约最小数量，请调整金额或比例')
    return format(part, 'f')


def exit_reason(p, px):
    d = p['d']
    if p.get('strategy')=='trail4':
        gain = d*(px/p['entry']-1)
        p['peak'] = max(p.get('peak',0), gain)
        if p['peak'] >= p['trigger']-1e-12:
            p['trail'] = p['entry']*(1+d*p['peak']*(1-p['giveback']))
    if d*(px-p['sl']) <= 0:
        return '止损'
    if d*(px-p['target']) >= 0:
        return '对侧全平'
    if p.get('trail') is not None and d*(px-p['trail']) <= 0:
        return '回撤全平'
    if p['part'] and not p['taken'] and d*(px-p['tp']) >= 0:
        return 'TP1'


def fresh():
    return dict(enabled=False, position=None, pending=None, orders=[], used=[], error='',
                config=dict(cap=100, sl=3.5, tp=3, share=75))


class Engine:
    def __init__(self):
        self.lock = threading.RLock()
        self.key = None
        self.session = ''
        self.balance = None
        self.rows = {}
        self.locks = {}
        self.running = set()
        for path in ROOT.glob('*.json'):
            if coin_ok(path.stem):
                row = json.loads(path.read_text('utf8'))
                row.update(enabled=False, last=None)
                self.rows[path.stem] = row

    def save(self, coin):
        ROOT.mkdir(exist_ok=True)
        path = ROOT / (coin+'.json')
        tmp = path.with_suffix('.tmp')
        tmp.write_text(json.dumps(self.rows[coin], allow_nan=False), encoding='utf8')
        os.replace(tmp, path)

    def guard(self, coin):
        with self.lock:
            return self.locks.setdefault(coin, threading.RLock())

    def view(self):
        with self.lock:
            key = self.key
            return dict(exchange=key.exchange if key else None, paper=key.paper if key else True,
                        hint=key.masked_key if key else '', balance=self.balance, session=self.session,
                        coins={c:dict({k:v for k,v in x.items() if k!='fingerprint'}, running=c in self.running)
                               for c,x in self.rows.items()})

    def connect(self, b):
        with self.lock:
            check(not self.running, '请先停止全部策略，持仓期间不可切换')
            check(b.get('exchange') in ('okx','bitget') and type(b.get('paper')) is bool, '环境无效')
            vals = [b.get(k) for k in ('api_key','api_secret','passphrase')]
            check(all(isinstance(v,str) and 0<len(v.strip())<=256 for v in vals), '请填写三项凭据')
            key = creds.Creds(b['exchange'], *[s.strip() for s in vals], paper=b['paper'], label='laotang')
            for x in self.rows.values():
                if x['position'] or x['pending']:
                    check(x['fingerprint']==fingerprint(key), '请重连原账户并核对仓位')
            balance = Swap(key, 'BTC').account()
            self.key, self.balance, self.session = key, balance, secrets.token_hex(12)

    def verify(self, x, venue):
        p = x['position']
        check(venue.position() == (number(p['size'])*p['d'] if p else 0),
              '交易所仓位变化或已触发止损，请核对挂单和仓位')

    def settle(self, coin, venue):
        x = self.rows[coin]
        intent = x['pending']
        fill = venue.confirm(intent)
        reason = intent['reason']
        if reason=='开仓':
            px, d = fill['price'], intent['d']
            cfg = x['config']
            if d*(intent['target']-px)/px <= cfg['tp']/100:
                intent['part'] = None
            x['position'] = dict(intent, entry=px, taken=False, tp=px*(1+d*cfg['tp']/100),
                                 sl=px*(1-d*cfg['sl']/100), time=fill['time'])
        elif reason=='TP1':
            p = x['position']
            p.update(size=format(number(p['size'])-number(intent['size']), 'f'), taken=True)
        else:
            x['position'] = None
        x['orders'] = [dict(fill, strategy=intent.get('strategy','split'), reason=reason, paper=self.key.paper, exchange=self.key.exchange)] + x['orders'][:99]
        x['pending'] = None
        self.save(coin)

    def order(self, coin, venue, reason, plan=None):
        x = self.rows[coin]
        check(not x['pending'], '有待核对委托')
        self.verify(x, venue)
        if plan is None:
            p = x['position']
            plan = {k:p[k] for k in ('d','size','unit')}
            plan['strategy'] = p.get('strategy','split')
            if reason=='TP1':
                plan['size'] = p['part']
        else:
            check(not x['position'] and x['enabled'] and slot(now_ms())==plan['at'], '开仓版本已变更')
        intent = dict(plan, reason=reason, closing=reason!='开仓', client='LT'+secrets.token_hex(13))
        x['pending'] = intent
        self.save(coin)
        intent['id'] = venue.send(intent)
        self.save(coin)
        self.settle(coin, venue)

    def refresh_filter(self,coin,x):
        at = now_ms()
        if (x.get('filter') or {}).get('at')!=at//(H//4)*(H//4):
            x['filter'] = trend_snapshot(coin,at)

    def tick(self, coin, venue):
        x = self.rows[coin]
        p = x['position']
        if not p and (not x.get('levels') or x['levels']['at']!=slot(now_ms())):
            x.update(levels=levels(coin, slot(now_ms())), used=[], last=None)
            self.save(coin)
        if not p and x['enabled'] and x['config'].get('strategy')=='trail4':
            self.refresh_filter(coin,x)
        px = venue.quote()
        prev = x.get('last')
        x.update(last=px, updated=now_ms())
        if p:
            old_peak = p.get('peak')
            reason = exit_reason(p, px)
            if old_peak!=p.get('peak'):
                self.save(coin)
            if reason:
                self.order(coin, venue, reason)
            elif now_ms()-x.get('checked',0)>30000:
                self.verify(x, venue)
                x['checked'] = now_ms()
            return
        if not x['enabled'] or not prev:
            return
        lv, cfg = x['levels'], x['config']
        for idx,line in enumerate(lv['lines']):
            d = 1 if idx<2 else -1
            if idx in x['used'] or not (d*(prev-line)>0 >= d*(px-line)):
                continue
            x['used'].append(idx)
            self.save(coin)
            skip = '报价偏离超过0.5%' if abs(px/line-1)>.005 else ''
            if not skip and cfg.get('strategy')=='trail4':
                skip = blocked(x['filter'],d)
            if not skip and idx in (0,2) and rush(coin,d):
                skip = '分钟急涨跌'
            if skip:
                x['skips'] = [dict(at=now_ms(),level=NAMES[idx],price=px,reason=skip)] + x.get('skips',[])[:49]
                self.save(coin)
                continue
            target = lv['lines'][2 if d==1 else 0]
            check(venue.account()['available']>=cfg['cap'], '可用 USDT 不足')
            plan = venue.plan(dict(entry=line, d=d, stop=px*(1-d*cfg['sl']/100),
                                   qty=cfg['cap']/px, target=target), cfg['cap'])
            if cfg.get('strategy')=='trail4':
                check(x['filter']['at']==now_ms()//(H//4)*(H//4),'过滤版本变化，请重新核对')
                plan.update(strategy='trail4', part=None, trigger=cfg['tp']/100,
                            giveback=cfg['giveback']/100, peak=0., snapshot=x['filter'])
            else:
                _,step,minimum,_ = venue.spec()
                plan['part'] = split(plan['size'],cfg['share'],step,minimum)
            plan.update(at=lv['at'], target=target, level=NAMES[idx], lines=lv['lines'])
            self.order(coin,venue,'开仓',plan)
            return

    def pause(self, coin, exc):
        x = self.rows[coin]
        self.running.discard(coin)
        x.update(enabled=False, error=str(exc) if isinstance(exc,Halt) else '交易所或行情异常，请核对仓位与委托')
        self.save(coin)

    def step(self, coin):
        with self.guard(coin):
            if coin not in self.running:
                return
            x = self.rows[coin]
            try:
                self.tick(coin, Swap(self.key,coin))
                x['error'] = ''
                if not x['enabled'] and not x['position']:
                    self.running.discard(coin)
                    self.save(coin)
            except Exception as exc:
                if not x['pending'] and (not isinstance(exc,Halt) or str(exc).startswith(('交易所报价过期','交易所请求失败 market/ticker'))):
                    x['error'] = '行情或连接异常，正在重试'
                else:
                    self.pause(coin,exc)

    def command(self, b):
        action = b.get('action')
        if action=='connect':
            return self.connect(b)
        if action=='disconnect':
            with self.lock:
                check(self.key and b.get('session')==self.session, '账户已变化')
                check(not self.running and not any(row['pending'] or row['position'] for row in self.rows.values()), '请先停止并核对全部仓位')
                self.key, self.balance, self.session = None, None, ''
                return
        coin = b.get('coin')
        check(coin_ok(coin), '请输入币种代码，如 ETH')
        with self.guard(coin), self.lock:
            if action=='preview':
                check(coin not in self.running, '运行中请使用实时状态')
                lv = levels(coin,slot(now_ms()))
                x = self.rows.setdefault(coin,fresh())
                if x.get('levels',{}).get('at')!=lv['at']:
                    x['used'] = []
                if x['config'].get('strategy')=='trail4':
                    self.refresh_filter(coin,x)
                x.update(levels=lv)
                self.save(coin)
                return
            x = self.rows.get(coin)
            check(x is not None,'请先计算点位')
            if action=='remove':
                check(coin not in self.running and not x['pending'] and not x['position'],'请先停止并核对仓位')
                (ROOT/(coin+'.json')).unlink(missing_ok=True)
                del self.rows[coin]
                return
            if action=='save':
                check(coin not in self.running and not x['position'] and not x['pending'],'请先停止，持仓参数锁定')
                config = settings(b)
                if config.get('strategy')=='trail4':
                    self.refresh_filter(coin,x)
                if not x['config'].get('strategy'):
                    x['splitConfig'] = x['config'].copy()
                x['config'] = config
                self.save(coin)
                return
            check(self.key and b.get('session')==self.session, '请先连接账户或刷新页面')
            venue = Swap(self.key,coin)
            if action in ('start','flat','resume','clear'):
                check(b.get('confirm')==('模拟' if self.key.paper else '实盘')+coin, '请确认环境与品种')
            if action=='stop':
                x['enabled'] = False
                if not x['position']:
                    self.running.discard(coin)
            elif action in ('start','resume'):
                check(coin not in self.running and not x['pending'],'请先核对委托')
                check(bool(x['position'])==(action=='resume'),'请刷新仓位')
                self.verify(x,venue)
                if action=='start':
                    check(settings(b)==x['config'], '参数已改变，请保存后再启动')
                    lv = levels(coin,slot(now_ms()))
                    if x.get('levels',{}).get('at')!=lv['at']:
                        x['used'] = []
                    x['levels'] = lv
                    self.balance = venue.account()
                    check(self.balance['available']>=x['config']['cap'],'可用 USDT 不足')
                    venue.spec()
                x.update(enabled=action=='start', fingerprint=fingerprint(self.key), error='', last=None)
                self.save(coin)
                self.running.add(coin)
                return
            elif action=='flat':
                check(x['position'] and not x['pending'], '无可平仓位或待核对委托')
                self.running.discard(coin)
                x['enabled'] = False
                try:
                    self.order(coin,venue,'手动平仓')
                except Exception as exc:
                    self.pause(coin,exc)
                    raise
            elif action=='review':
                check(coin not in self.running,'请先停止')
                if x['pending']:
                    self.settle(coin,venue)
                self.verify(x,venue)
                x['error'] = ''
            elif action=='clear':
                check(coin not in self.running and not venue.position(), '需停止并确认交易所已空仓')
                x.update(position=None,pending=None,error='',enabled=False)
            else:
                raise Halt('未知操作')
            self.save(coin)


engine = Engine()


async def worker():
    async def loop(coin):
        while coin in engine.running:
            await asyncio.to_thread(engine.step,coin)
            await asyncio.sleep(3)
    tasks = {}
    try:
        while True:
            for coin in tuple(engine.running):
                if coin not in tasks or tasks[coin].done():
                    tasks[coin] = asyncio.create_task(loop(coin))
            await asyncio.sleep(1)
    finally:
        for task in tasks.values():
            task.cancel()
        await asyncio.gather(*tasks.values(),return_exceptions=True)


@router.get('/trade')
def status(request:Request,response:Response):
    authorize(request)
    response.headers['Cache-Control']='no-store'
    return engine.view()


@router.post('/trade')
def update(request:Request, body:dict):
    authorize(request)
    try:
        engine.command(body)
        return engine.view()
    except Halt as exc:
        raise HTTPException(409,str(exc)) from None
    except Exception:
        raise HTTPException(409,'操作失败，请检查行情、合约和账户状态') from None
