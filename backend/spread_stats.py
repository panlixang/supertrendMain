"""A10 observation statistics. No access to trading APIs."""
from collections import Counter

HOUR=3600000


def counters():
    return dict(signals=0,opened=0,skipped=0,closed=0,wins=0,gross=0.,fee=0.,slip=0.,
                net=0.,delay=0,decay=0.,seconds=0.,worst=0.)


def bucket():
    return dict(frames=0,usable=0,statuses={},exits={},routes={},skips={},**counters())


def increment(d,key):
    d[key]=d.get(key,0)+1


def observe(hours,x,rows):
    t=x['last']
    h=hours.setdefault(t//HOUR*HOUR,bucket())
    h['frames']+=1
    h['usable']+=bool(rows)
    for row in rows:
        increment(h['statuses'],row['status'])

    def record(row,**values):
        key='|'.join(row[k] for k in ('coin','long','short'))
        for target in (h,h['routes'].setdefault(key,counters())):
            for k,v in values.items():
                target[k]=min(target[k],v) if k=='worst' else target[k]+v

    if x['pending'] and x['pending']['signal']==t:
        record(x['pending'],signals=1)
    if x['events'] and x['events'][0].get('resolved')==t:
        event=x['events'][0]
        if x['position']:
            p=x['position']
            record(p,opened=1,delay=t-event['signal'],decay=event['edge']-p['edge'])
        else:
            increment(h['skips'],event['outcome'])
            record(event,skipped=1)
    if x['trades'] and x['trades'][0]['closed']==t:
        p=x['trades'][0]
        record(p,closed=1,wins=int(p['net']>0),gross=p['gross'],fee=p['fee'],slip=p['slip'],
               net=p['net'],seconds=(t-p['opened'])/1000,worst=p['net'])
        increment(h['exits'],p['exit'])


def combine(buckets):
    result=bucket()
    for b in buckets:
        for k,v in b.items():
            if k=='routes':
                for key,row in v.items():
                    target=result[k].setdefault(key,counters())
                    for field,value in row.items():
                        target[field]=min(target[field],value) if field=='worst' else target[field]+value
            elif isinstance(v,dict):
                result[k]=dict(Counter(result[k])+Counter(v))
            elif k=='worst':
                result[k]=min(result[k],v)
            else:
                result[k]+=v
    return result


def summary(hours):
    totals=combine(hours.values())
    hourly=[]
    for t,b in sorted(hours.items(),reverse=True):
        hourly.append(dict(t=t,**{k:b[k] for k in ('frames','usable','signals','opened','skipped','closed','wins','net')}))
    routes=[]
    for key,v in totals.pop('routes').items():
        c,l,s=key.split('|')
        routes.append(dict(coin=c,long=l,short=s,**v))
    return dict(totals,hourly=hourly,routes=sorted(routes,key=lambda r:-r['net']))
