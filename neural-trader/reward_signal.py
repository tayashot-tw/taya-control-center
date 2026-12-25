"""Engineered reward/punishment, based on fee-adjusted portfolio value."""
from decimal import Decimal
from bigone_client import decimal


def reward_signal(equity,reference):
    equity=decimal(equity)
    if reference is None:
        return {'kind':'NEUTRAL','value':0.,'delta_usdt':'0','return_fraction':'0',
                'basis':'fee_adjusted_equity_including_unrealized','baseline_reset':True}
    reference=decimal(reference)
    if reference<=0:
        raise ValueError('Invalid reward reference equity')
    delta=equity-reference
    change=delta/reference
    threshold=max(Decimal('.0001'),reference*Decimal('.00001'))
    strength=Decimal(0) if abs(delta)<=threshold else min(Decimal(1),abs(change)/Decimal('.01'))
    value=float(strength if delta>0 else -strength)
    return {'kind':'REWARD' if value>0 else 'PUNISHMENT' if value<0 else 'NEUTRAL',
            'value':value,'delta_usdt':str(delta),'return_fraction':str(change),
            'basis':'fee_adjusted_equity_including_unrealized','baseline_reset':False}
