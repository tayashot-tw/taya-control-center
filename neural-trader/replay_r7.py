"""Read-only, past-only candidate filter audit. No exchange calls or estimated fills."""
from collections import Counter
from datetime import datetime, timedelta, timezone
from decimal import Decimal as D
import json
from pathlib import Path
from statistics import median
from decision_context import minute_bid_range

TZ=timezone(timedelta(hours=8))


def stamp(event):
    return datetime.fromisoformat(event['time']).timestamp()


def local(t):
    return datetime.fromtimestamp(t,TZ).isoformat(timespec='seconds')


def read(path, start, end):
    result=[]
    with path.open('rb') as f:
        for line in f:
            if not line.endswith(b'\n'):break
            row=json.loads(line)
            if row.get('live') is True and start<=stamp(row)<=end:
                result.append(row)
    return result


def evaluate(rows):
    counts=Counter()
    activity=[]
    pending=None
    for i,x in enumerate(rows):
        d=x['decision']
        action=d.get('pending_order_action')
        if d.get('worker_revision')!='2.5.0-r6':
            continue
        pair=x['pair']
        counts['decisions']+=1
        if d.get('raw_side')=='BUY':counts['raw_buy']+=1
        if d.get('skipped'):counts['skipped']+=1
        if d.get('outside_pullback'):counts['beyond_5min']+=1
        if pending and action=='CANCEL':
            j,price,skip,gap,coverage=pending
            pending=None
            asks=[D(z['mark_ask']) for z in rows[j+1:i+1] if not z['decision'].get('skipped')]
            cap=d.get('buy_ceiling')
            cause=('trend_lost' if cap is None else 'above_cap' if price>D(cap)
                   else 'below_floor' if d.get('reach_floor') and price<D(d['reach_floor'])
                   else 'price_or_size')
            matched=bool(asks) and min(asks)<=price
            # This is a separate, retrospective observation. It never feeds the filter.
            after=[D(z['mark_ask']) for z in rows[j+1:j+19] if not z['decision'].get('skipped')
                   and 0 < stamp(z)-stamp(rows[j])<=300]
            complete=stamp(rows[-1])-stamp(rows[j])>=300
            activity.append(dict(time=local(stamp(rows[j])),seconds=round(stamp(x)-stamp(rows[j]),2),
                                 gap_ticks=gap,samples=coverage,skip=skip,
                                 seen_ask_at_or_below=matched,
                                 five_min_ask_at_or_below=(min(after)<=price if complete and after else None),
                                 cancel_proxy=cause))
        o=x.get('order')
        if not o or o['side']!='BID':continue
        counts['submitted_buys']+=1
        history=minute_bid_range(rows[max(0,i-60):i],pair,x['capital_epoch'],d['decision_slot'])
        bid=D(d.get('review_bid',x['mark_bid']))
        price=D(o['price'])
        tick=D('.00001') if pair=='KAS-USDT' else D('.01')
        skip=bool(history and bid-price>bid*D(history['p90'])+tick)
        pending=i,price,skip,int((bid-price)/tick),history.get('samples',0)
    if activity:
        counts['cancelled_pairs']=len(activity)
        counts['median_seconds']=median(x['seconds'] for x in activity)
        counts['median_tick_gap']=median(x['gap_ticks'] for x in activity)
        counts['rejected_by_short_range']=sum(x['skip'] for x in activity)
        counts['observed_ask_touch']=sum(x['seen_ask_at_or_below'] for x in activity)
        counts['cancel_proxy']=dict(Counter(x['cancel_proxy'] for x in activity))
        counts['5min_observed_touches_by_filter']=dict(Counter('skip' if x['skip'] else 'pass'
              for x in activity if x['five_min_ask_at_or_below'] is True))
    return dict(counts),activity


def report(folder,cutoff=float('inf')):
    last=read(folder/'events.jsonl',0,cutoff)
    end=stamp(last[-1])
    rows=[x for x in last if stamp(x)>=end-86400]
    rev=[x for x in rows if x['decision'].get('worker_revision')=='2.5.0-r6']
    dt=[x['decision']['compute_seconds'] for x in rev]
    assets,details={},{}
    for a in ('PAXG','KAS'):
        data=read(folder/f'events-{a}.jsonl',end-86400,end)
        assets[a],details[a]=evaluate(data)
        assets[a]['orders_all']=sum(bool(x.get('order')) for x in data)
        assets[a]['base_changes']=sum(D(x['base'])!=D(y['base']) for x,y in zip(data,data[1:]))
    return dict(start=local(stamp(rows[0])),end=local(end),decisions=len(rows),
                submitted=sum(bool(x.get('order')) for x in rows),
                cancelled=sum(x['decision'].get('pending_order_action')=='CANCEL' for x in rows),
                rev6_start=local(stamp(rev[0])),rev6_decisions=len(rev),
                rev6_compute_median=round(median(dt),3),rev6_compute_max=max(dt),
                rev6_missing_slots=sum(max(0,(y['decision']['decision_slot']-x['decision']['decision_slot'])//20-1)
                                       for x,y in zip(rev,rev[1:])),
                assets=assets,details=details)


if __name__=='__main__':
    print(json.dumps(report(Path(__file__).resolve().parent/'runs'/'bigone-dual-live'),indent=2))
