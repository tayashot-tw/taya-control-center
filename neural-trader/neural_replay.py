"""Offline comparison of the existing decoder and a two-timescale readout."""

import argparse
from bisect import bisect_left
from collections import Counter, deque
from datetime import datetime
from decimal import Decimal, InvalidOperation
import json
import math
from pathlib import Path


def observations(path, limit):
    with path.open(encoding='utf-8') as source:
        lines = deque(source, maxlen=limit)
    by_time = {}
    for line in lines:
        try:
            event = json.loads(line)
            stamp = datetime.fromisoformat(event['time']).timestamp()
            decision = event['decision']
            left, right = (float(decision[key]) for key in ('left_hz', 'right_hz'))
            gate = int(decision['gate_spikes'])
            side = decision['side']
            if side not in ('BUY', 'SELL', 'HOLD') or gate < 0:
                continue
            if not all(math.isfinite(x) and x >= 0 for x in (left, right)):
                continue
            base, cash, equity = (Decimal(event[k]) for k in ('base', 'cash', 'equity_usdt'))
            price = float((equity - cash) / base) if base > 0 else None
            if price is not None and (not math.isfinite(price) or price <= 0):
                price = None
            by_time[stamp] = (stamp, event.get('capital_epoch', 0), left, right, gate, side, price)
        except (ValueError, KeyError, TypeError, InvalidOperation, OverflowError):
            continue
    return sorted(by_time.values())


def compare(rows):
    stamps = [row[0] for row in rows]
    baseline, candidate = Counter(), Counter()
    fast = slow = 0.0
    previous_time = previous_epoch = None
    retained = 0
    evaluated = 0
    for index, (stamp, epoch, left, right, gate, side, price) in enumerate(rows):
        elapsed = stamp - previous_time if previous_time is not None else 30
        if epoch != previous_epoch or elapsed > 180:
            fast = slow = 0.0
            elapsed = 30
        previous_time, previous_epoch = stamp, epoch
        evidence = (right - left) / (left + right + 1 / 0.3) if gate else 0.0
        fast_decay = 2 ** (-elapsed / 30)
        slow_decay = 2 ** (-elapsed / 120)
        fast = fast_decay * fast + (1 - fast_decay) * evidence
        slow = slow_decay * slow + (1 - slow_decay) * evidence
        direction = {'BUY': 1, 'SELL': -1, 'HOLD': 0}[side]
        # Only confirm existing executable proposals, including the raw motor direction.
        confirmed = direction != 0 and gate > 0 and all(
            direction * signal > 0 for signal in (evidence, fast, slow)
        )
        target = bisect_left(stamps, stamp + 300, lo=index + 1)
        if price is None or target == len(rows):
            continue
        future_time, future_epoch, *_, future_price = rows[target]
        if future_time > stamp + 390 or future_epoch != epoch or future_price is None:
            continue
        evaluated += 1
        if direction == 0:
            continue
        move = direction * (future_price / price - 1)
        result = 'correct' if move > 0 else 'wrong' if move < 0 else 'flat'
        baseline[result] += 1
        if confirmed:
            candidate[result] += 1
            retained += 1
    return {'observations': len(rows), 'evaluated': evaluated, 'horizon_seconds': 300,
            'fast_half_life_seconds': 30, 'slow_half_life_seconds': 120,
            'baseline': dict(baseline), 'candidate': dict(candidate), 'retained_signals': retained}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('events', type=Path)
    parser.add_argument('--limit', type=int, default=3000)
    args = parser.parse_args()
    if args.limit < 2:
        parser.error('--limit must be at least 2')
    print(json.dumps(compare(observations(args.events, args.limit)), indent=2))
