"""Credit confirmed inventory changes to their submitting observation.

The five-minute midpoint is a local markout versus leaving the inventory
unchanged. It is neither a hypothetical fill nor a realized round trip.
"""
from decimal import Decimal as D
import math

from bigone_client import decimal
from reward_signal import reward_signal


HORIZON = 300
MAX_AGE = 390


def origin(state, cursor):
    """No association for pre-upgrade, manual, recovery or policy exit orders."""
    if cursor is None:
        return {}
    return {'origin': {'cursor': cursor, 'epoch': state.get('capital_epoch', 0),
                       'reference': state['reward_reference_equity']}}


def record_fill(state, intent, base_after, cash_after, now):
    """Called inside the same ledger save as the reconciled inventory update."""
    info = intent.get('origin')
    if not info or info['epoch'] != state.get('capital_epoch', 0):
        return
    db = base_after - decimal(state['base'])
    dq = cash_after - decimal(state['cash'])
    side = intent['payload']['side']
    if not ((side == 'BID' and db > 0 > dq) or (side == 'ASK' and db < 0 < dq)):
        return
    seq = state.get('fill_sequence', 0) + 1
    state['fill_sequence'] = seq
    state.setdefault('unscored_fills', []).append({
        **info, 'seq': seq, 'observed_at': now, 'side': side,
        'delta_base': str(db), 'delta_cash': str(dq),
    })


def evaluate(state, last_seq, bid, ask, now):
    """Plan a checkpoint update. No ledger mutation until brain.save succeeds."""
    bid, ask = decimal(bid), decimal(ask)
    if bid <= 0 or ask < bid or not math.isfinite(now):
        raise ValueError('Invalid quote or clock for delayed credit')
    waiting, scored = [], []
    expired = 0
    # Process only a contiguous prefix. A restart between checkpoint and
    # ledger writes must not reapply a previously committed update.
    for item in state.get('unscored_fills', []):
        if item['seq'] <= last_seq:
            continue
        age = now - item['observed_at']
        if waiting:
            waiting.append(item)
            continue
        if (item['epoch'] != state.get('capital_epoch', 0)
                or not math.isfinite(age) or not 0 <= age <= MAX_AGE):
            expired += 1
        elif age < HORIZON or (ask - bid) / bid > D('.01'):
            waiting.append(item)
            continue
        else:
            # Actual net changes already account for fees in either asset.
            mid = (bid + ask) / 2
            delta = decimal(item['delta_cash']) + decimal(item['delta_base']) * mid
            ref = decimal(item['reference'])
            value = reward_signal(ref + delta, ref)['value']
            scored.append({**item, 'age_seconds': round(age, 3),
                           'mid': str(mid), 'markout_usdt': str(delta), 'value': value})
        last_seq = item['seq']
    retain = {item['cursor'] for item in waiting}
    pending = state.get('pending') or {}
    if pending.get('origin'):
        retain.add(pending['origin']['cursor'])
    return {'last_seq': last_seq, 'retain': retain, 'waiting': waiting,
            'scored': scored, 'expired': expired}
