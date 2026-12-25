"""Read-only execution analysis and bounded equity sampling for BTC TFM-V6-A."""
DAY = 86400000
BOOKS = ('actual', 'theory')


def equity(book, price):
    p = book['position']
    return book['cash'] + (p['qty']*p['d']*(price-p['entry']) if p else 0)


def sample(account):
    """Record live observations only. Never value a past position at a future quote."""
    tick = account.get('tick')
    if not tick or not (account['enabled'] or any(
            account[k]['position'] or account[k]['orders'] for k in BOOKS)):
        return
    at = tick['at']
    if 'observations' not in account:
        account['observations'] = dict(since=at, days=[], peaks={}, maxGap=0, last=at)
    state = account['observations']
    if not account['enabled'] and not any(account[k]['position'] for k in BOOKS) and state.get('idle'):
        return
    state['idle'] = not account['enabled'] and not any(account[k]['position'] for k in BOOKS)
    if at < state['last']:
        return
    state['maxGap'] = max(state['maxGap'], at-state['last'])
    state['last'] = at
    point = [at]
    for key in BOOKS:
        nav = equity(account[key], tick['price'])
        point.append(nav)
        peak = state['peaks'].setdefault(key, dict(value=nav, at=at, drawdown=0,
                                                  longest=0, trough=None))
        peak['longest'] = max(peak['longest'], at-peak['at'])
        if nav >= peak['value']:
            peak.update(value=nav, at=at)
        elif peak['value']>0:
            dd = 1-nav/peak['value']
            if dd>peak['drawdown']:
                peak.update(drawdown=dd, trough=at)
    recent = state.setdefault('recent', [])
    if recent and recent[-1][0]//300000 == at//300000:
        recent[-1] = point
    else:
        recent.append(point)
        del recent[:-288]
    days = state['days']
    if days and days[-1][0]//DAY == at//DAY:
        days[-1] = point
    else:
        days.append(point)
        del days[:-730]


def stats(book):
    position = book['position']
    fees = funding = slip = gross_value = 0.
    worst = closed = wins = reduced = 0
    side = {k: dict(n=0, wins=0, net=0.) for k in ('多','空')}
    episodes = []
    for x in reversed(book['orders']):
        fees += x['fee']
        buy = x['side'] in ('开多','平空')
        sign = 1 if buy else -1
        ref = x['price']/(1+sign*x['slippage']/10000)
        slip += sign*(x['price']-ref)*x['qty']
        gross_value += ref*x['qty']
        if 'net' not in x:
            if x['before']>=4:
                reduced += 1
                if episodes:
                    episodes[-1]['count'] += 1
            continue
        closed += 1
        win = x['net']>0
        wins += int(win)
        funding += x['funding']
        row = side[x['side'][-1]]
        row['n'] += 1
        row['wins'] += int(win)
        row['net'] += x['net']
        current = x['before']+1 if x['net']<0 else 0
        worst = max(worst,current)
        if current==4:
            episodes.append(dict(start=x['time'],end=None,count=0,net=0.))
        elif x['before']>=4 and episodes:
            episodes[-1]['net'] += x['net']
            if not current:
                episodes[-1]['end'] = x['time']
    if position:
        funding += position['funding']
    return dict(fees=fees,funding=funding,slip=slip,
                slipBp=slip*10000/gross_value if gross_value else None,
                costBp=(fees+slip)*10000/gross_value if gross_value else None,
                worst=worst,closed=closed,wins=wins,reduced=reduced,
                episodes=episodes[::-1],side=side)


def view(account):
    """Computed after transaction commit, never stored in the account."""
    metrics = {key: stats(account[key]) for key in BOOKS}
    def entries(k):
        return {(x['signalTime'],x['side']) for x in account[k]['orders']
                if x['side'].startswith('开')}
    theory,actual = entries('theory'),entries('actual')
    metrics.update(expected=len(theory),matched=len(theory&actual),
                   unmatched=len(theory-actual),extra=len(actual-theory))
    return dict(account,monitor=metrics)

