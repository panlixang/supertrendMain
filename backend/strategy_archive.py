"""Long-term journals in the strategy's own SQLite transaction. No account API."""
import json
import time


def encode(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(',', ':'))


def record(db, stream, kind, key, value):
    db.execute('''CREATE TABLE IF NOT EXISTS history(
        stream TEXT, kind TEXT, event TEXT, saved INTEGER, data TEXT NOT NULL,
        PRIMARY KEY(stream,kind,event))''')
    db.execute('INSERT OR IGNORE INTO history VALUES(?,?,?,?,?)',
               (stream, kind, str(key), int(time.time()*1000), encode(value)))


def ledger(db, name, state, field, count):
    # Import all still-available rows on first write, then only new entries.
    marker = '_saved_' + field
    total = state[count]
    for i, trade in enumerate(state[field]):
        if total-i <= state.get(marker, -1):
            break
        record(db, name, 'trade', total-i, trade)
    state[marker] = total


def change_account(db, a, change):
    # Both reset implementations replace the book objects. Keep pre-reset state
    # and assign a new series even when the new starting capital is identical.
    original = a['actual']
    prior = dict(a)
    before = {k: len(a[k]['orders']) for k in ('actual','theory')}
    old_audit = len(a['audit'])
    change(a)
    db.execute('CREATE TABLE IF NOT EXISTS resets(id INTEGER PRIMARY KEY, saved INTEGER, data TEXT)')
    run = db.execute('SELECT coalesce(max(id),0) FROM resets').fetchone()[0]
    if original is not a['actual']:
        db.execute('INSERT INTO resets(saved,data) VALUES(?,?)', (int(time.time()*1000), encode(prior)))
        archive_account(db, str(run), prior, {}, 0)
        run += 1
        before, old_audit = {}, 0
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='history'").fetchone():
        before, old_audit = {}, 0
    archive_account(db, str(run), a, before, old_audit)
    del a['audit'][192:]


def archive_account(db, stream, a, before, old_audit):
    record(db, stream, 'model', 0, {k:a.get(k) for k in ('model','initial','symbol')})
    for k in ('actual','theory'):
        orders = a[k]['orders']
        for i, order in enumerate(orders[:len(orders)-before.get(k,0)]):
            record(db, stream, k, len(orders)-i, order)
    for signal in a['audit'][:len(a['audit'])-old_audit]:
        record(db, stream, 'signal', signal['time'] if 'time' in signal else encode(signal), signal)
    if a.get('signal'):
        record(db, stream, 'decision', a['last'], a['signal'])
    obs = a.get('observations') or {}
    recent = obs.get('recent') or []
    for point in (recent[-1:] if before else recent):
        record(db, stream, 'equity', point[0], point)


def execution(db, name, previous, current):
    # Never copy keys, fingerprints, management sessions or balances into history.
    db.execute('CREATE TABLE IF NOT EXISTS imported(stream TEXT PRIMARY KEY)')
    migrated = db.execute('SELECT 1 FROM imported WHERE stream=?',(name,)).fetchone()
    for account in ((current,) if migrated else (previous, current)):
        if not account:
            continue
        orders = account.get('orders', [])
        head = (previous or {}).get('orders') or []
        if account.get('ids') != (previous or {}).get('ids') or account.get('fingerprint') != (previous or {}).get('fingerprint'):
            head = []
        for order in orders:
            if migrated and head and order == head[0]:
                break
            key = [order.get(k) for k in ('exchange','paper','id','client','time')]
            record(db, name, 'fill', encode(key), dict(order=order, config=account.get('config')))
        pending = account.get('pending')
        for intent in pending if isinstance(pending,list) else [pending]:
            if intent:
                record(db,name,'intent',encode(intent),intent)
        if account.get('lastResult') and orders and not account.get('position') and not pending and (
                not migrated or (previous or {}).get('position')):
            record(db,name,'result',orders[0].get('time'),account['lastResult'])
        engine = account.get('engine') or {}
        for item in engine.get('audit',[]):
            if migrated and item.get('time',0) <= ((previous or {}).get('engine') or {}).get('last',0):
                break
            record(db,name,'audit',[account.get('started'),item.get('time')],item)
        if engine.get('signal'):
            record(db, name, 'signal', [account.get('started'),engine.get('last')], engine['signal'])
        if isinstance(account.get('signal'),dict):
            s = account['signal']
            record(db,name,'signal',s.get('at',account.get('started')),s)
    if not migrated:
        db.execute('INSERT INTO imported VALUES(?)',(name,))
