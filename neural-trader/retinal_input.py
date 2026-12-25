"""Sample the chart and deliver scalar features to real MaleCNS photoreceptors."""
import math
from statistics import median

import numpy as np


_PERIODS = ('1m', '15m', '1h', '1d')
_LAGS = (1, 8)
_FEES = ('maker_fee_rate', 'taker_fee_rate', 'round_trip_fee_rate')
_HISTORY = ('buy_fraction', 'sell_fraction', 'hold_fraction', 'silent_fraction',
            'inventory_change_fraction')
_LOCAL = len(_PERIODS) * len(_LAGS)
_EXTERNAL = (len(_PERIODS) - 1) * len(_LAGS)
_GROUPS = _LOCAL + 4 + len(_FEES) + 1 + len(_HISTORY)
_POLARITY = np.array([1, -1, -1, 1], dtype=np.float32)


def _finite(value):
    number = float(value)
    if not math.isfinite(number):
        raise ValueError('Nonfinite retinal feature')
    return number


def _fraction(value):
    return 2 * min(1., max(0., _finite(value))) - 1.


def _move(value, scale):
    value = _finite(value)
    return value / math.hypot(scale, value)


def movement_scale(bars, lag):
    """Keep the original 3% floor, widen for volatile horizons using past closes."""
    prior = [_finite(bar['close']) for bar in bars[-100:-1]]
    if any(value <= 0 for value in prior):
        raise ValueError('Invalid prior close')
    moves = [abs(b / a - 1) for a, b in zip(prior, prior[lag:])]
    return max(.03, median(moves)) if moves else .03


def _external(snapshot, period, lag, scale):
    if period == '1m' or not snapshot:
        return None
    values = []
    for source in snapshot.get('sources', {}).values():
        bar = source.get(period, {})
        if bar.get('status') != 'ok':
            continue
        try:
            values.append(_finite(bar[f'return_{lag}']))
        except (KeyError, TypeError, ValueError):
            continue
    return _move(median(values), scale) if values else None


class RetinalInput:
    """Keep native UV sampling except for paired codes in the constraint strip.

    Eight local returns, seven constraints and six history features use 21
    groups. Six external returns share the corresponding local groups so a
    missing venue does not introduce a separate stimulus or reduce local drive.
    """

    def __init__(self, uv):
        uv = np.asarray(uv)
        if (uv.ndim != 2 or uv.shape[1] != 2 or not np.isfinite(uv).all()
                or np.any(uv < 0) or np.any(uv > 1)):
            raise ValueError('Invalid retinal UV coordinates')
        self.x = np.rint(uv[:, 0] * 319).astype(np.intp)
        self.y = np.rint(uv[:, 1] * 179).astype(np.intp)
        # These rows are already covered by constraint_image. Sample actual
        # receptors by horizontal quantile, including a pair on each half.
        cells = np.flatnonzero(self.y < 14)
        count = 2 * _GROUPS
        halves = []
        left = uv[cells, 0] < .5
        for half in (cells[left], cells[~left]):
            if len(half) < count:
                raise ValueError('Too few photoreceptors in the constraint strip')
            ordered = half[np.lexsort((half, uv[half, 1], uv[half, 0]))]
            ranks = ((np.arange(count) + .5) * len(ordered) / count).astype(np.intp)
            halves.append(ordered[ranks].reshape(2, _GROUPS))
        self.groups = np.vstack(halves).T

    def sample(self, image, candles, daily_candles, quarter_hour_candles, hourly_candles,
               trade_constraints=None, external_trends=None, recent_context=None):
        image = np.asarray(image, dtype=np.float32)
        if (image.shape != (180, 320) or not np.isfinite(image).all()
                or np.any(image < 0) or np.any(image > 1)):
            raise ValueError('Invalid retinal image')
        sampled = image[self.y, self.x]
        features = []
        external_used = 0
        weight = (min(.2, max(0., _finite(external_trends.get('external_input_weight', .2))))
                  if external_trends else 0.)
        for period, bars in zip(_PERIODS, (candles, quarter_hour_candles, hourly_candles, daily_candles)):
            if len(bars) <= max(_LAGS):
                raise ValueError('Insufficient closed candles for retinal returns')
            current = _finite(bars[-1]['close'])
            for lag in _LAGS:
                previous = _finite(bars[-1-lag]['close'])
                if min(current, previous) <= 0:
                    raise ValueError('Invalid close price')
                scale = movement_scale(bars, lag)
                signal = _move(current / previous - 1, scale)
                external = _external(external_trends, period, lag, scale) if weight else None
                if external is not None:
                    signal += weight * (external - signal)
                    external_used += 1
                features.append(signal)

        if trade_constraints is None:
            features.extend([None] * (4 + len(_FEES)))
        else:
            for side in ('BUY', 'SELL'):
                bounds = trade_constraints[side]
                features.extend((_fraction(bounds['minimum_fraction']),
                                 1. if bounds['feasible'] else -1.))
            for key in _FEES:
                fee = trade_constraints.get(key)
                features.append(_fraction(_finite(fee) / .01) if fee is not None else None)

        if recent_context and recent_context.get('status') == 'ok':
            features.append(math.tanh(_finite(recent_context['marked_return']) / .01))
            features.extend(_fraction(recent_context[key]) for key in _HISTORY)
        else:
            features.extend([None] * (1 + len(_HISTORY)))

        # At 24 mV full scale even the dimmest code exceeds the 7 mV gap
        # from rest to threshold. Opposite signs redistribute the same drive.
        used = 0
        for cells, value in zip(self.groups, features, strict=True):
            if value is not None:
                sampled[cells] = .56 + .24 * value * _POLARITY
                used += 1
        return sampled, {'channels_active': used + external_used,
                         'channels_total': _GROUPS + _EXTERNAL,
                         'receptors_used': 4 * used}
