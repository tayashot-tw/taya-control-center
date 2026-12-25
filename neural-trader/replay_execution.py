"""Read-only comparison on logged quotes. No keys, exchange requests or live ledger writes."""
from collections import Counter
from datetime import datetime
from decimal import Decimal as D
import json
from pathlib import Path

from bigone_client import neural_plan, neural_trade_context
from neural_policy import decode_activity
from strategy_update import Rules
from trade_runner import pending_policy


def read_events(directory):
    marker=json.loads((directory/'observation-baseline.json').read_text(encoding='utf8'))
    rows=[]
    with (directory/'events.jsonl').open(encoding='utf8') as source:
        for line in source:
            if not line.endswith('\n'):
                continue
            event=json.loads(line)
            if not event.get('live') or event.get('capital_epoch')!=marker['capital_epoch']:
                continue
            if datetime.fromisoformat(event['time']).timestamp()>=marker['time']:
                rows.append(event)
    return marker,rows


def compare(rows,weighted,keep_priority,require_cross=True):
    strategy=Rules(confidence_power=2 if weighted else 1,
                   reprice_fee_fraction=1 if keep_priority else 0)
    base,cash=D(rows[0]['base']),D(rows[0]['cash'])
    pending=None
    turnover=cost=D(0)
    placements=cancels=fills=keeps=0
    peak=None
    drawdown=D(0)
    for row in rows:
        d=row['decision']
        rules={**d['trade_constraints'],'base_scale':4,'quote_scale':4}
        rules['min_quote_value']=rules['minimum_order_usdt']
        rules['max_quote_value']=rules['maximum_order_usdt']
        bid,ask=D(row['mark_bid']),D(row['mark_ask'])
        fee=D(rules['maker_fee_rate'])
        # A quote crossing the resting price is a conservative proxy. The
        # touch scenario instead assumes a fill when the same-side quote
        # passes our order. Neither estimates actual queue position.
        if pending:
            order=pending['payload']
            amount,price=D(order['amount']),D(order['price'])
            buy=order['side']=='BID'
            crossed=ask<=price if buy else bid>=price
            passed=bid<price if buy else ask>price
            if crossed or (not require_cross and passed):
                value=amount*price
                base+=amount*(1-fee) if buy else -amount
                cash+=-value if buy else value*(1-fee)
                assert min(base,cash)>=0
                cost+=value*fee
                turnover+=value
                fills+=1
                pending=None
        equity=cash+base*bid*(1-D(rules['taker_fee_rate']))
        if peak is None:
            start=peak=equity
        peak=max(peak,equity)
        drawdown=max(drawdown,peak-equity)
        free_base,free_cash=base,cash
        if pending:
            if buy:
                free_cash-=price*amount
            else:
                free_base-=amount
        bounds=neural_trade_context(free_base,free_cash,D(d['input_bid']),D(d['input_ask']),rules)
        decision=decode_activity(d['left_hz'],d['right_hz'],d['gate_spikes'],
                                 sell_only=free_cash==0,trade_constraints=bounds,strategy=strategy)
        payload=None
        if ask-bid<=bid*D('.01'):
            payload,_=neural_plan(decision,base,cash,bid,ask,rules)
        action=pending_policy(pending,decision,payload,4)
        if action=='KEEP':
            keeps+=int(bool(decision.get('keep_reason')))
            continue
        if action=='CANCEL':
            cancels+=1
            pending=None
        if payload:
            pending={'payload':payload}
            placements+=1
    return dict(placements=placements,cancels=cancels,kept_by_fee=keeps,fills=fills,
                turnover=turnover,fees=cost,pnl=equity-start,drawdown_usdt=drawdown)


def report(directory):
    marker,rows=read_events(directory)
    if len(rows)<2:
        raise ValueError('Need consecutive decisions from the observation period')
    last=rows[-1]
    end_price=D(last['mark_bid'])*(1-D(last['decision']['taker_fee_rate']))
    net=D(last['cash'])+D(last['base'])*end_price
    held=D(rows[0]['cash'])+D(rows[0]['base'])*end_price
    fills=[e for r in rows for e in r['decision']['learning']['evaluations']
           if e['observed_at']>=marker['time']]
    result=dict(start=rows[0]['time'],end=last['time'],observations=len(rows),
                pnl=net-D(marker['equity_usdt']),vs_first_inventory=net-held,
                decisions=Counter(r['decision']['side'] for r in rows),
                inventory_changes=sum(x['base']!=y['base'] for x,y in zip(rows,rows[1:])),
                five_minute_markout={s:dict(count=len(items),negative=sum(D(x['markout_usdt'])<0 for x in items),
                      usdt=sum(D(x['markout_usdt']) for x in items))
                      for s in ('BID','ASK') if (items:=[e for e in fills if e['side']==s])})
    for scenario,cross in [('cross',True),('same_side_passed',False)]:
        result[scenario]={label:compare(rows,weighted,keep,cross) for label,weighted,keep in
                          [('previous',False,False),('size_only',True,False),('combined',True,True)]}
    return result


if __name__=='__main__':
    print(json.dumps(report(Path(__file__).parent/'runs'/'bigone-dual-live'),indent=2,default=str))
