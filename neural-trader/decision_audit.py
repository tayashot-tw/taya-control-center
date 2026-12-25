"""Read-only, chronological audit of recorded signals and portfolio marks."""
import argparse
from bisect import bisect_left
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from itertools import groupby
import json
import math
from pathlib import Path
from statistics import median


MAX_GAP = timedelta(seconds=180)
HORIZON = timedelta(seconds=300)
LATEST = timedelta(seconds=390)
DIRECTION = {'BUY': 1, 'HOLD': 0, 'SELL': -1}


def timestamp(value):
    stamp = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if stamp.tzinfo is None:
        raise ValueError('Time zone required')
    return stamp.astimezone(timezone.utc)


@dataclass(frozen=True)
class Observation:
    time: datetime
    version: dict
    base: Decimal
    cash: Decimal
    equity: Decimal
    bid: Decimal | None
    side: str
    evidence: float
    submitted: bool
    maker_order: tuple | None


def observation(event):
    d = event['decision']
    version = {
        'live': event.get('live'), 'capital_epoch': event.get('capital_epoch'),
        'model': d.get('model'), 'decoder': d.get('decoder'), 'sensory_format': d.get('sensory_format'),
        'retina_version': d.get('retina_version'),
        'learning': (d.get('learning') or {}).get('version'),
        'execution_basis': (d.get('recent_execution_context') or {}).get('execution_basis'),
    }
    base, cash, equity = (Decimal(str(event[k])) for k in ('base', 'cash', 'equity_usdt'))
    if not all(x.is_finite() and x >= 0 for x in (base, cash, equity)):
        raise ValueError('Invalid ledger values')
    if event.get('mark_bid') is not None:
        bid = Decimal(str(event['mark_bid']))
    else:
        bid = (equity - cash) / base if base else None
    if bid is not None and (not bid.is_finite() or bid <= 0):
        raise ValueError('Invalid mark')
    if (event.get('mark_bid') is not None or not base) and cash + base * (bid or 0) != equity:
        raise ValueError('Mark disagrees with ledger')
    left, right = float(d['left_hz']), float(d['right_hz'])
    gate = d['gate_spikes']
    if (not math.isfinite(left + right) or min(left, right) < 0 or
            type(gate) is not int or gate < 0 or d['side'] not in DIRECTION):
        raise ValueError('Invalid neural activity')
    evidence = (right - left) / (left + right + 1 / .3) if gate else 0.
    maker_order = None
    order = event.get('order') or {}
    if order.get('post_only') and d.get('maker_fee_rate') is not None:
        price, amount, fee = (Decimal(str(v)) for v in
                              (order['price'], order['amount'], d['maker_fee_rate']))
        if (not all(x.is_finite() for x in (price, amount, fee)) or min(price, amount) <= 0
                or abs(fee) > Decimal('.05') or order['side'] not in ('BID', 'ASK')):
            raise ValueError('Invalid maker order')
        maker_order = (order['side'], price, amount, fee)
    return Observation(timestamp(event['time']), version, base, cash, equity, bid,
                       d['side'], evidence, bool(order), maker_order)


def maker_cost_proxy(rows):
    """Check consistency with the last resting limit, without assuming a fill."""
    order = None
    fees = notional = Decimal(0)
    delays = []
    for a, b in zip(rows, rows[1:]):
        if a.submitted:
            order = a.maker_order
            placed = a.time
        if b.time - a.time > MAX_GAP:
            order = None
        db, dc = b.base - a.base, b.cash - a.cash
        if order and db * dc < 0:
            side, price, remaining, rate = order
            quantity = -dc / price if db > 0 else -db
            discrepancy = db * price + dc * (1 - rate) if db > 0 else db * price * (1 - rate) + dc
            if ((side == 'BID') == (db > 0) and quantity <= remaining
                    and abs(discrepancy) <= Decimal('1e-9')):
                notional += quantity * price
                fees += quantity * price * rate
                delays.append((b.time - placed).total_seconds())
                order = (side, price, remaining - quantity, rate)
            else:
                order = None
    return {'consistent_intervals':len(delays),
            'estimated_fee_usdt':str(fees) if delays else None,
            'estimated_notional_usdt':str(notional) if delays else None,
            'median_seconds_to_observed_change': round(median(delays), 2) if delays else None}


def accounting(rows):
    first, last = rows[0], rows[-1]
    intervals = Counter()
    turnover = balance_effect = market_effect = Decimal(0)
    for a, b in zip(rows, rows[1:]):
        db, dc = b.base - a.base, b.cash - a.cash
        if db * dc < 0:
            intervals['buy' if db > 0 else 'sell'] += 1
            turnover += abs(dc)
            intervals['during_hold'] += b.side == 'HOLD'
        elif db or dc:
            intervals['other'] += 1
        # Δequity = Δcash + Δbase * bid_after + base_before * Δbid.
        if b.bid is None and a.base:
            intervals['unpriced'] += 1
        else:
            balance_effect += dc + db * (b.bid or 0)
            market_effect += a.base * ((b.bid or 0) - (a.bid or 0))
    hold = None if first.base and last.bid is None else first.cash + first.base * (last.bid or 0)

    def pct(end):
        if first.equity and end is not None:
            return round(float((end / first.equity - 1) * 100), 5)

    return {
        'submitted_events': sum(x.submitted for x in rows),
        'net_buy_intervals': intervals['buy'], 'net_sell_intervals': intervals['sell'],
        'opposed_changes_on_hold_rows': intervals['during_hold'],
        'other_balance_changes': intervals['other'],
        'net_cash_turnover_proxy_usdt': str(turnover),
        'maker_cost_proxy': maker_cost_proxy(rows),
        'marked_change_usdt': str(last.equity - first.equity),
        'marked_return_pct': pct(last.equity), 'initial_mix_hold_return_pct': pct(hold),
        'versus_hold_usdt': str(last.equity - hold) if hold is not None else None,
        'unpriced_intervals': intervals['unpriced'],
        'balance_effect_usdt': None if intervals['unpriced'] else str(balance_effect),
        'market_effect_usdt': None if intervals['unpriced'] else str(market_effect),
    }


def score_signals(rows):
    stamps = [x.time for x in rows]
    counts = {name: {'baseline': Counter(), 'two_timescale': Counter()}
              for name in ('all', 'nonoverlap')}
    resume = eligible = 0
    # Never use a label across a gap, even if both endpoints look valid.
    breaks = [i for i in range(1, len(rows)) if stamps[i] - stamps[i-1] > MAX_GAP]
    start = 0
    for end in breaks + [len(rows)]:
        fast = slow = 0.
        for i in range(start, end):
            x = rows[i]
            elapsed = (x.time - stamps[i-1]).total_seconds() if i > start else 30
            fast_decay, slow_decay = 2 ** (-elapsed / 30), 2 ** (-elapsed / 120)
            fast = fast_decay * fast + (1 - fast_decay) * x.evidence
            slow = slow_decay * slow + (1 - slow_decay) * x.evidence
            j = bisect_left(stamps, x.time + HORIZON, i + 1, end)
            if j == end or stamps[j] > x.time + LATEST or x.bid is None or rows[j].bid is None:
                continue
            eligible += 1
            direction = DIRECTION[x.side]
            if not direction:
                continue
            keep = all(direction * value > 0 for value in (x.evidence, fast, slow))
            move = direction * (rows[j].bid - x.bid)
            result = 'correct' if move > 0 else 'wrong' if move < 0 else 'flat'
            # Select nonoverlapping windows on baseline times, then apply the filter.
            windows = ('all', 'nonoverlap') if i >= resume else ('all',)
            for name in windows:
                counts[name]['baseline'][result] += 1
                if keep:
                    counts[name]['two_timescale'][result] += 1
            if i >= resume:
                resume = j
        start = end

    def metrics(c):
        n = c['correct'] + c['wrong']
        return {'signals': n + c['flat'], 'correct': c['correct'], 'wrong': c['wrong'],
                'flat': c['flat'], 'accuracy_ex_flat_pct': round(100 * c['correct'] / n, 2) if n else None}

    return {'gaps': len(breaks), 'labeled_rows_including_hold': eligible,
            **{k: {name: metrics(c) for name, c in group.items()} for k, group in counts.items()}}


def audit(path, until=None, latest=False):
    rows = []
    partial = False
    with path.open('rb') as source:
        for line_no, line in enumerate(source, 1):
            try:
                event = json.loads(line)
            except (json.JSONDecodeError, UnicodeDecodeError) as exc:
                if not line.endswith(b'\n'):
                    partial = True
                    break
                raise ValueError(f'Invalid JSON at line {line_no}') from exc
            try:
                row = observation(event)
            except (ValueError, InvalidOperation, KeyError, TypeError, AttributeError, OverflowError) as exc:
                raise ValueError(f'Invalid observation at line {line_no}') from exc
            if rows and row.time <= rows[-1].time:
                raise ValueError(f'Duplicate or reversed timestamp at line {line_no}')
            if until is not None and row.time > until:
                break
            rows.append(row)
    if not rows:
        raise ValueError('No observations in range')
    versions = [list(group) for _, group in groupby(rows, key=lambda x: x.version)]
    groups = []
    for segment in (versions[-1:] if latest else versions):
        groups.append({'version': segment[0].version, 'rows': len(segment),
                       'start': segment[0].time.isoformat(), 'end': segment[-1].time.isoformat(),
                       'accounting': accounting(segment), 'signals': score_signals(segment)})
    return {
        'ignored_partial_tail': partial, 'groups': groups,
        'method': [
            'Consecutive versions and capital epochs only. Missing legacy labels are unknown.',
            'Bid from mark_bid or (equity_usdt - cash) / base. Accounting includes gaps within each group.',
            'Turnover sums absolute net cash deltas for opposite asset moves. No fill count or exact fees.',
            'Maker proxy requires the preceding post-only limit, remaining quantity and a received-asset fee consistent with net deltas. Timing is from submitted event to observed change.',
            'Balance effect includes fees, spread and marking time. Market effect uses prior inventory.',
            'First event 300-390s later, both bids required, no gap >180s. Nonoverlap uses baseline windows.',
            '30s and 120s motor traces filter existing signals. Direction accuracy is not execution P&L.',
        ],
    }


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('events', type=Path)
    parser.add_argument('--until', type=timestamp, help='Inclusive ISO-8601 cutoff with time zone')
    parser.add_argument('--latest', action='store_true', help='Show only the last contiguous version')
    args = parser.parse_args()
    print(json.dumps(audit(args.events, args.until, args.latest), indent=2, allow_nan=False))
