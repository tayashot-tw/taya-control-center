"""Compare recorded rates with calibrated sizing; no fill or P&L simulation."""
import argparse
import json
from pathlib import Path
from statistics import median
from neural_policy import decode_activity, DECODER


def compare(rows):
    result=[]
    for row in rows:
        old=row['decision']
        new=decode_activity(old['left_hz'],old['right_hz'],old['gate_spikes'],
            sell_only=old.get('action_constraint')=='SELL_OR_HOLD',
            trade_constraints=old.get('trade_constraints'))
        result.append((old,new))
    orders=[(a,b) for a,b in result if a['side']!='HOLD']
    return {'decisions':len(result),'direction_changes':sum(a['side']!=b['side'] for a,b in result),
        'active_readouts':len(orders),
        'old_max_strength_count':sum(a.get('sizing_strength')==1 for a,b in orders),
        'new_max_strength_count':sum(b['sizing_strength']==1 for a,b in orders),
        'old_median_fraction':median(a['allocation_fraction'] for a,b in orders) if orders else None,
        'new_median_fraction':median(b['allocation_fraction'] for a,b in orders) if orders else None}


def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('snapshot',type=Path)
    directory=parser.parse_args().snapshot
    rows=[json.loads(x) for x in (directory/'events.jsonl').read_text(encoding='utf-8').splitlines()]
    rows=[r for r in rows if r['decision'].get('decoder')=='balance-minimum-and-fee-aware-rate-price-and-size-v6']
    split=int(len(rows)*.7)
    report={'decoder':DECODER,'scope':'recorded_rate_readout_only_not_profit_backtest',
            'parameter_selection':'one-spike evidence prior; no P&L parameter fitting',
            'early_70_percent':compare(rows[:split]),'later_30_percent':compare(rows[split:]),
            'submitted_event_readouts':compare([r for r in rows if r.get('order')])}
    (directory/'readout-validation.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
    print(json.dumps(report))


if __name__=='__main__':main()
