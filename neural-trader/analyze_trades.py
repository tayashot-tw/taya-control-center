"""Read-only decision audit. Inventory changes are NOT exchange fill records."""
import argparse
from collections import Counter
from datetime import datetime, timedelta, timezone
from decimal import Decimal as D
import json
from pathlib import Path


def summarize(rows):
    if not rows:
        raise ValueError('No decisions in selected interval')
    sides=Counter(r['decision']['side'] for r in rows)
    silent=sum(r['decision'].get('left_hz')==r['decision'].get('right_hz')==0 for r in rows)
    changes=[]
    for before,after in zip(rows,rows[1:]):
        base=D(after['base'])-D(before['base']);cash=D(after['cash'])-D(before['cash'])
        if base or cash:
            changes.append({'time':after['time'],'base_delta':str(base),'cash_delta':str(cash),
                            'direction':'BUY' if base>0 and cash<0 else 'SELL' if base<0 and cash>0 else 'OTHER'})
    first,last=rows[0],rows[-1]
    initial,final=D(first['equity_usdt']),D(last['equity_usdt'])
    max_equity=initial;drawdown=D(0)
    for row in rows:
        equity=D(row['equity_usdt']);max_equity=max(max_equity,equity)
        if max_equity>0:drawdown=max(drawdown,(max_equity-equity)/max_equity)
    # Events store a portfolio mark, not bid/ask depth. Infer the very same mark
    # for a passive holding comparison only; never infer hypothetical executions.
    mark=(final-D(last['cash']))/D(last['base']) if D(last['base'])>0 else None
    benchmark=D(first['cash'])+D(first['base'])*mark if mark else None
    return {'start':first['time'],'end':last['time'],'decisions':len(rows),
        'sides':dict(sides),'silent_motor_decisions':silent,
        'gate_closed':sum(not r['decision'].get('gate_spikes') for r in rows),
        'submitted_order_events':sum(bool(r.get('order')) for r in rows),
        'inventory_change_intervals':len(changes),'inventory_changes':changes,
        'initial_marked_equity_usdt':str(initial),'final_marked_equity_usdt':str(final),
        'marked_pnl_usdt':str(final-initial),'marked_return_pct':str((final/initial-1)*100),
        'max_observed_drawdown_pct':str(drawdown*100),
        'passive_hold_final_mark_usdt':str(benchmark) if benchmark is not None else None,
        'versus_passive_hold_usdt':str(final-benchmark) if benchmark is not None else None,
        'notes':dict(Counter(r.get('execution_note','') for r in rows)),
        'limitations':['Inventory changes may combine partial fills; not an exact fill count.',
            'Equity marks are not fee-adjusted liquidation quotes.',
            'No historical order book, complete OHLC inputs or exchange fill/fee records: no execution backtest or exact fee total.']}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('snapshot',type=Path)
    parser.add_argument('--hours',type=int,default=72)
    args=parser.parse_args()
    lines=(args.snapshot/'events.jsonl').read_text(encoding='utf-8').splitlines()
    rows=[];partial=0
    for index,line in enumerate(lines):
        try: rows.append(json.loads(line))
        except json.JSONDecodeError:
            if index!=len(lines)-1:raise
            partial+=1
    cutoff=datetime.fromisoformat(rows[-1]['time'])-timedelta(hours=args.hours)
    rows=[r for r in rows if datetime.fromisoformat(r['time'])>=cutoff]
    report=summarize(rows);report['ignored_partial_last_line']=partial
    (args.snapshot/'analysis.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    brief={k:v for k,v in report.items() if k not in ('inventory_changes','notes')}
    (args.snapshot/'report.md').write_text('# 近期神經交易稽核\n\n'+json.dumps(brief,ensure_ascii=False,indent=2)+
        '\n\n數字來自本機事件紀錄；不代表已核對交易所逐筆成交。\n',encoding='utf-8')
    print(json.dumps(brief,ensure_ascii=True))


if __name__=='__main__':main()
