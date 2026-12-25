"""Bounded decision budget and past-only execution sensory context."""
import json
import math
import time
from datetime import datetime
from decimal import Decimal


class DecisionDeadlineExceeded(TimeoutError):pass


def remaining(deadline,clock=time.monotonic):
    value=deadline-clock() if deadline is not None else 20.
    if value<=0:raise DecisionDeadlineExceeded('本輪決策預算已到，捨棄舊訊號')
    return value


def buy_baseline(rows, pair, candle):
    """One observation per prior closed minute, no look-ahead or cross-market mixing."""
    from statistics import median
    from portfolio import wide_spread
    try:
        current=datetime.fromisoformat(candle).timestamp()
    except (TypeError,ValueError,OverflowError,OSError):
        return {}
    samples={}
    for row in rows:
        try:
            if row.get('pair')!=pair:
                continue
            end=datetime.fromisoformat(row['candle']).timestamp()
            if not current-1800<=end<current:
                continue
            if datetime.fromisoformat(row['time']).timestamp()<end+60:
                continue
            d=row['decision']
            raw=d.get('raw_side')
            if raw not in ('BUY','SELL','HOLD') or d.get('skipped'):
                continue
            b,a=map(float,(row['mark_bid'],row['mark_ask']))
            if not (0<b<=a and math.isfinite(a)) or wide_spread(Decimal(str(b)),Decimal(str(a))):
                continue
            strength=float(d['directional_strength'])
            if 0<=strength<=1:
                samples[end]=(raw,strength)
        except (ValueError,KeyError,TypeError,OverflowError,OSError):
            continue
    recent=[samples[key] for key in sorted(samples)[-15:]]
    buys=[strength for raw,strength in recent if raw=='BUY']
    return dict(minutes=len(recent),buys=len(buys),median_buy=median(buys) if buys else None,
                persistent=len(recent)==15 and len(buys)>=12)


def minute_bid_range(rows, pair, epoch, now):
    """Observed declines of the best bid over three successive 20s slots.
    No interpolation across missing slots. Never infer trades from quote touches.
    """
    from portfolio import wide_spread
    from decimal import InvalidOperation
    points = {}
    for r in rows[-60:]:
        try:
            d = r['decision']
            slot = d['decision_slot']
            stamp = datetime.fromisoformat(r['time'])
            if (r.get('pair')!=pair or r.get('capital_epoch',0)!=epoch or d.get('skipped')
                    or type(slot) is not int or stamp.tzinfo is None
                    or not now-1260 <= slot <= stamp.timestamp() <= now
                    or stamp.timestamp()-slot>30):
                continue
            bid, ask = Decimal(str(r['mark_bid'])), Decimal(str(r['mark_ask']))
            if (bid.is_finite() and ask.is_finite() and 0<bid<=ask
                    and not wide_spread(bid,ask)):
                points[slot]=bid
        except (KeyError,ValueError,TypeError,InvalidOperation,OverflowError,OSError):
            continue
    if not points or now-max(points)>65:
        return {}
    drops=[]
    for slot,bid in points.items():
        future=[points.get(slot+offset) for offset in (20,40,60)]
        if all(future):
            drops.append(max(Decimal(0),1-min(future)/bid))
    if len(drops)<24:
        return {}
    drops.sort()
    return {'samples':len(drops),'p90':str(drops[(9*len(drops)-1)//10])}


def recent_execution(path,epoch=0,now=None,*,pair=None,candle=None):
    now=time.time() if now is None else now
    try:
        with path.open('rb') as f:
            f.seek(0,2);f.seek(max(0,f.tell()-512000));lines=f.read().decode('utf-8',errors='replace').splitlines()
        rows=[]
        for line in lines:
            try:
                row=json.loads(line);stamp=datetime.fromisoformat(row['time']).timestamp()
                if not isinstance(row,dict) or not isinstance(row.get('decision'),dict):continue
                if pair and row.get('pair')!=pair:continue
                if row['decision']['side'] not in ('BUY','SELL','HOLD'):continue
                if any(not math.isfinite(float(row[k])) or float(row[k])<0 for k in ('base','cash','equity_usdt')):continue
                if now-21600<=stamp<=now and row.get('capital_epoch',0)==epoch:rows.append(row)
            except (ValueError,KeyError,TypeError):continue
        rows.sort(key=lambda r:datetime.fromisoformat(r['time']).timestamp())
        baseline=buy_baseline(rows,pair,candle) if pair and candle else {}
        bid_range=minute_bid_range(rows,pair,epoch,now) if pair else {}
        rows=rows[-20:]
        if len(rows)<2:return {'status':'insufficient_history','samples':len(rows)}
        n=len(rows);first,last=float(rows[0]['equity_usdt']),float(rows[-1]['equity_usdt'])
        pnl=(last-first)/first if first>0 else 0.
        buys = sells = changes = 0
        for previous, current in zip(rows, rows[1:]):
            base_delta = Decimal(str(current['base'])) - Decimal(str(previous['base']))
            cash_delta = Decimal(str(current['cash'])) - Decimal(str(previous['cash']))
            changes += bool(base_delta or cash_delta)
            buys += base_delta > 0 and cash_delta < 0
            sells += base_delta < 0 and cash_delta > 0
        intervals = n - 1
        if not math.isfinite(pnl):return {'status':'invalid_history','samples':0}
        return {'status':'ok','samples':n,'buy_baseline':baseline,'minute_bid_range':bid_range,'last_time':rows[-1]['time'],'marked_return':pnl,
            'buy_fraction':buys/intervals,
            'sell_fraction':sells/intervals,
            'hold_fraction':(intervals-buys-sells)/intervals,
            'execution_basis':'net_inventory_deltas',
            'inventory_buy_intervals':buys,'inventory_sell_intervals':sells,
            'silent_fraction':sum(r['decision'].get('left_hz')==r['decision'].get('right_hz')==0 for r in rows)/n,
            'inventory_change_fraction':changes/(n-1),'basis':'past_marked_equity_not_exact_fill_PnL'}
    except OSError:return {'status':'unavailable','samples':0}


def history_image(image,context):
    result=image.copy()
    if not context or context.get('status')!='ok':return result
    features=[.5+.5*math.tanh(context['marked_return']/.01)]+[context[k] for k in
        ('buy_fraction','sell_fraction','hold_fraction','silent_fraction','inventory_change_fraction')]
    for i,value in enumerate(features):
        if not math.isfinite(value) or not 0<=value<=1:raise ValueError('Invalid execution context')
        row=26+i*2;result[row:row+2]=.85*result[row:row+2]+.15*value
    return result
