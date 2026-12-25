"""Explicit engineering readout of neural rates; no price-based trade selection."""
import math
from strategy_update import Rules

DECODER = 'confidence-weighted-size-v8'
# One spike / cell in the current 300 ms observation. A zero opposing rate
# should not make a single noisy spike indistinguishable from sustained firing.
READOUT_PRIOR_HZ = 1/.3


def inventory_mode(base,cash):
    if not all(math.isfinite(x) and x>=0 for x in (base,cash)):
        raise ValueError('Invalid inventory')
    if base==0 and cash==0:
        return 'STOP'
    return 'SELL_OR_HOLD' if cash==0 else 'BUY_SELL_HOLD'


def decode_activity(left_hz, right_hz, gate_spikes, sell_only=False, trade_constraints=None,
                    observation_seconds=.3, strategy=Rules()):
    if (not all(math.isfinite(x) and x>=0 for x in (left_hz,right_hz)) or
            not isinstance(gate_spikes,int) or gate_spikes<0):
        raise ValueError('Invalid neural activity')
    if not math.isfinite(observation_seconds) or observation_seconds<=0:
        raise ValueError('Invalid observation duration')
    difference=right_hz-left_hz
    raw_side='HOLD' if not gate_spikes or abs(difference)<1 else ('BUY' if difference>0 else 'SELL')
    hold_reason=('MOTOR_SILENT' if left_hz==right_hz==0 else 'GATE_SILENT' if not gate_spikes
                 else 'WEAK_RATE_DIFFERENCE' if abs(difference)<1 else None)
    # User-specified inventory mask: a cashless account's first actual order must sell.
    # Preserve the raw readout so the constraint is never presented as spontaneous choice.
    side='SELL' if sell_only and raw_side=='BUY' else raw_side
    total=left_hz+right_hz
    directional_strength=0.0 if not total else min(1.,abs(difference)/total)
    prior_hz=1/observation_seconds
    evidence_confidence=total/(total+prior_hz)
    # Directional imbalance alone is noisy for very sparse observations.
    # One spike above silence uses 1/4 of the feasible interval; sustained
    # one-sided firing can still approach the exchange maximum.
    strength=directional_strength*evidence_confidence**strategy.confidence_power
    fraction=0.0 if side=='HOLD' else strength
    minimum_veto=None
    if trade_constraints is not None and side!='HOLD':
        bounds=trade_constraints[side]
        if not bounds['feasible']:
            side='HOLD'
            fraction=0.0
            minimum_veto='NO_FEASIBLE_PARTIAL_ORDER'
            hold_reason='NO_FEASIBLE_ORDER'
        else:
            lo,hi=float(bounds['minimum_fraction']),float(bounds['maximum_fraction'])
            if not 0<=lo<=hi<=1:
                raise ValueError('Invalid exchange sizing interval')
            fraction=min(1.,lo+(hi-lo)*strength)
    # Strong activity imbalance quotes nearer the touch; weak imbalance is more passive.
    offset=None if side=='HOLD' else .5+49.5*(1-directional_strength)
    return {'side':side,'raw_side':raw_side,'allocation_fraction':fraction,
            'hold_reason':hold_reason if side=='HOLD' else None,
            **({k:trade_constraints[k] for k in ('maker_fee_rate','taker_fee_rate','fee_source')}
               if trade_constraints is not None else {}),
            'sizing_strength':strength,'trade_constraints':trade_constraints,
            'directional_strength':directional_strength,'evidence_confidence':evidence_confidence,
            'readout_prior_hz':prior_hz,
            'minimum_order_veto':minimum_veto,
            'limit_offset_bps':offset,
            'action_constraint':'SELL_OR_HOLD' if sell_only else 'BUY_SELL_HOLD',
            'constraint_applied':bool((sell_only and raw_side=='BUY') or minimum_veto),
            'strategy_version':strategy.version,'confidence_power':strategy.confidence_power,
            'reprice_fee_fraction':strategy.reprice_fee_fraction,'decoder':DECODER}
