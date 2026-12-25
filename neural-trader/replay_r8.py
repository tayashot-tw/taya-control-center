"""Audit only. No private API, models, order writes or simulated profit."""
import json
from collections import Counter
from datetime import datetime, timezone, timedelta
from decimal import Decimal as D
from pathlib import Path

from entry_quality import assess

ROOT = Path(__file__).resolve().parent
TZ = timezone(timedelta(hours=8))


def stamp(text):
    return datetime.fromisoformat(text).timestamp()


def show(t):
    return datetime.fromtimestamp(t,TZ).isoformat(timespec='seconds')


def rows(suffix, end):
    path=ROOT/'runs/bigone-dual-live'/('events'+suffix+'.jsonl')
    with path.open('rb') as stream:
        for line in stream:
            if not line.endswith(b'\n'):
                break
            e=json.loads(line)
            if e.get('live') is True and stamp(e['time'])<=end:
                yield e


def compare(data, symbol):
    pair=symbol+'-USDT'
    assert data['pair']==pair
    end=data['end']
    tape=sorted(((stamp(t['created_at']),t) for t in data['trades']),key=lambda x:x[0])
    minutes=sorted(((stamp(c['time']),c) for c in data['candles'] if stamp(c['time'])+60<=end),
                   key=lambda x:x[0])
    scale=5 if symbol=='KAS' else 2
    tick=D(1).scaleb(-scale)
    new=Counter()
    counts=Counter()
    matches=[]
    pending=None
    for e in rows('-'+symbol,end):
        assert e['pair']==pair
        d=e['decision']
        t=stamp(e['time'])
        slot=d.get('decision_slot')
        if d.get('pending_order_action')=='CANCEL' and pending:
            order,quality=pending
            pending=None
            opening=stamp(order['time'])
            px=D(order['order']['price'])
            if opening>=minutes[0][0] and t<=minutes[-1][0]+60:
                # Full minute lows overestimate proximity at the boundaries.
                lows=[D(c['low']) for start,c in minutes if start<t and start+60>opening and D(c['volume'])>0]
                counts['orders_in_minute_window']+=1
                if lows and min(lows)>px:
                    counts['even_full_minute_lows_above_bid']+=1
                elif lows:
                    counts['ambiguous_minute_touches']+=1
            if opening>=tape[0][0] and t<=tape[-1][0]:
                prints=[D(tr['price']) for at,tr in tape if opening<at<=t]
                matches.append(dict(opened=show(opening),cancelled=show(t),
                    revision=order['decision'].get('worker_revision'),limit=str(px),
                    trades=len(prints),minimum=str(min(prints)) if prints else None,
                    gap_ticks=int((min(prints)-px)/tick) if prints else None,
                    original_cancel_reason=d.get('cancel_reason'),slot_replay=quality))
        quality=None
        if (slot and tape[0][0]+60<=slot<=tape[-1][0] and d.get('proposed_price')
                and d.get('selection',{}).get('side')=='BUY'):
            # Freeze the observed candidate, restrict market evidence to the decision slot.
            # Nothing after this slot enters the price test. The original submission
            # used a slightly later review quote, so this is a diagnostic, not a backtest.
            hist=[c for start,c in minutes if start+60<=slot]
            past=[tr for at,tr in tape if at<=slot]
            quality=assess(pair,d['proposed_price'],d.get('review_bid',e['mark_bid']),
                           scale,hist,past,slot)
            new[quality['status']]+=1
            if d['selection']['eligible']:
                counts['qualified_in_original']+=1
                counts['qualified_and_near']+=quality['status']=='NEAR'
        if e['order']:
            assert e['order']['side']=='BID'
            pending=(e,quality)
            counts['submitted']+=1
            counts['same_round_replacements']+=d.get('pending_order_action')=='CANCEL'
        if d.get('worker_revision')=='2.5.0-r7':
            counts['r7_rounds']+=1
            counts['r7_submitted']+=bool(e['order'])
    return dict(counts=counts,price_screen_only=new,matched_orders=matches,
                trade_coverage=[show(tape[0][0]),show(tape[-1][0])])


def report():
    data={s:json.loads((ROOT/'runs'/('r8-public-'+s+'.json')).read_text()) for s in ('PAXG','KAS')}
    end=min(d['end'] for d in data.values())
    events=list(rows('',end))
    result=dict(first=events[0]['time'],snapshot=show(end),last=show(stamp(events[-1]['time'])),
                decisions=len(events),orders=sum(bool(e['order']) for e in events),
                cancellations=sum(e['decision'].get('pending_order_action')=='CANCEL' for e in events))
    for symbol,book in data.items():
        result[symbol]=compare(dict(book,end=end),symbol)
    return result


if __name__=='__main__':
    print(json.dumps(report(),ensure_ascii=False,indent=2))
