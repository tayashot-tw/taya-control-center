"""Pure position-cap and fee-aware partial take-profit risk controls.

Independent of the neural decoder. Invalid configuration fails closed.
Never places market orders; partial take-profit uses passive post-only limit asks.
"""
from decimal import Decimal, ROUND_UP
import json

from bigone_client import D, PAIR, decimal, fee_reserve, floor, sizing_bounds, valid_order

DEFAULT = {
    'enabled': True,
    'max_position_fraction': '0.65',
    'take_profit_net_pct': '0.03',
    'take_profit_sell_fraction': '0.5',
}


def validate(value):
    if not isinstance(value, dict):
        raise ValueError('風控設定格式錯誤')
    result = {**DEFAULT, **value}
    if not isinstance(result['enabled'], bool):
        raise ValueError('風控啟用欄位格式錯誤')
    cap = Decimal(str(result['max_position_fraction']))
    tp = Decimal(str(result['take_profit_net_pct']))
    frac = Decimal(str(result['take_profit_sell_fraction']))
    if not cap.is_finite() or not D(0) <= cap <= D(1):
        raise ValueError('單幣倉位上限超出範圍（需介於 0–1）')
    if not tp.is_finite() or not D(0) <= tp <= D(5):
        raise ValueError('分批停利門檻超出範圍（需介於 0–5）')
    if not frac.is_finite() or not D(0) < frac <= D(1):
        raise ValueError('分批停利賣出比例超出範圍（需介於 0–1）')
    return {
        'enabled': result['enabled'],
        'max_position_fraction': str(cap),
        'take_profit_net_pct': str(tp),
        'take_profit_sell_fraction': str(frac),
    }


def load(path):
    if not path.exists():
        return dict(DEFAULT)
    return validate(json.loads(path.read_text(encoding='utf-8')))


def effective_cost_basis(memory, base):
    """Return total USDT cost basis of current base holdings, or None if unknown."""
    base = decimal(base)
    if base <= 0:
        return D(0)
    raw = memory.get('cost_basis_usdt')
    if raw is not None:
        cost = decimal(raw)
        if cost > 0:
            return cost
    # Safe bootstrap for pre-upgrade live positions that only recorded cumulative buy flow.
    flow = decimal(memory.get('flow', '0'))
    if flow < 0:
        return -flow
    return None


def record_position_cost(memory, prev_base, prev_cash, base_after, cash_after, intent=None):
    """Maintain weighted-average cost basis and take-profit anchor on confirmed fills."""
    prev_base = decimal(prev_base)
    prev_cash = decimal(prev_cash)
    base_after = decimal(base_after)
    cash_after = decimal(cash_after)
    db = base_after - prev_base
    dq = cash_after - prev_cash

    if base_after <= 0:
        memory['cost_basis_usdt'] = '0'
        memory['tp_anchor_price'] = None
        return

    if db > 0 and dq < 0:
        prev_cost = effective_cost_basis(memory, prev_base) or D(0)
        memory['cost_basis_usdt'] = str(prev_cost + (-dq))
        if prev_base <= 0:
            memory['tp_anchor_price'] = None
        return

    if db < 0 and dq > 0:
        prev_cost = effective_cost_basis(memory, prev_base)
        if prev_cost is not None and prev_base > 0:
            memory['cost_basis_usdt'] = str(prev_cost * (base_after / prev_base))
        if intent and intent.get('risk_reason') == 'PARTIAL_TAKE_PROFIT':
            px = decimal(intent['payload']['price'])
            old = decimal(memory['tp_anchor_price']) if memory.get('tp_anchor_price') else D(0)
            memory['tp_anchor_price'] = str(max(px, old))


def _resellable(base, amount, price, rules):
    maker = max(D(0), decimal(rules.get('maker_fee_rate', '0')))
    return sizing_bounds('SELL', base + amount * (1 - maker), D(0), price, rules)['feasible']


def position_cap_headroom(base, bid, total_equity, policy):
    """Return (headroom_usdt, current_fraction, cap) or None when cap is inactive."""
    if not policy or not policy.get('enabled'):
        return None
    cap = decimal(policy['max_position_fraction'])
    total_equity = decimal(total_equity)
    if cap <= 0 or cap >= 1 or total_equity <= 0:
        return None
    current_value = decimal(base) * decimal(bid)
    current_fraction = current_value / total_equity
    headroom = max(D(0), total_equity * cap - current_value)
    return headroom, current_fraction, cap


def apply_position_cap(payload, base, bid, total_equity, rules, policy):
    """Enforce single-market equity cap on BUY orders; never enlarges an order."""
    meta = {
        'position_capped': False,
        'position_cap_veto': False,
        'position_fraction_pct': None,
        'max_position_pct': None,
    }
    if not payload or payload.get('side') != 'BID':
        return payload, '', meta
    check = position_cap_headroom(base, bid, total_equity, policy)
    if check is None:
        return payload, '', meta
    headroom, current_fraction, cap = check
    meta['position_fraction_pct'] = round(float(current_fraction * 100), 2)
    meta['max_position_pct'] = round(float(cap * 100), 2)
    min_quote = decimal(rules['min_quote_value'])
    if headroom < min_quote:
        meta['position_cap_veto'] = True
        return None, f"已達單幣倉位上限 {cap * 100:.0f}%（目前佔比 {current_fraction * 100:.1f}%）", meta
    price = decimal(payload['price'])
    amount = decimal(payload['amount'])
    if amount * price <= headroom:
        return payload, '', meta
    trimmed = floor(headroom / price, rules['base_scale'])
    candidate = valid_order({**payload, 'amount': str(trimmed)}, rules)
    if not candidate or not _resellable(decimal(base), trimmed, min(decimal(bid), price), rules):
        meta['position_cap_veto'] = True
        return None, f"單幣倉位上限 {cap * 100:.0f}% 剩餘額度不足最低單額", meta
    meta.update(
        position_capped=True,
        before_cap_amount=payload['amount'],
        proposed_amount=candidate['amount'],
        proposed_quote_usdt=str(trimmed * price),
    )
    return candidate, '', meta


def plan_take_profit(pair, memory, base, bid, ask, rules, policy):
    """Build a passive post-only partial SELL when net gain exceeds threshold."""
    meta = {
        'tp_status': 'DISABLED',
        'tp_net_gain_pct': None,
        'tp_ref_price': None,
        'tp_avg_entry': None,
        'tp_target_pct': None,
    }
    if not policy or not policy.get('enabled'):
        return None, meta
    tp_net = decimal(policy['take_profit_net_pct'])
    sell_frac = decimal(policy['take_profit_sell_fraction'])
    if tp_net <= 0 or sell_frac <= 0:
        return None, meta
    meta['tp_target_pct'] = round(float(tp_net * 100), 3)
    base, bid, ask = decimal(base), decimal(bid), decimal(ask)
    if base <= 0 or bid <= 0 or ask < bid:
        meta['tp_status'] = 'NO_POSITION'
        return None, meta
    if ask > bid * D('1.01'):
        meta['tp_status'] = 'WIDE_SPREAD'
        return None, meta
    cost_basis = effective_cost_basis(memory, base)
    if cost_basis is None or cost_basis <= 0:
        meta['tp_status'] = 'NO_COST_BASIS'
        return None, meta
    avg_entry = cost_basis / base
    anchor = decimal(memory['tp_anchor_price']) if memory.get('tp_anchor_price') else None
    ref_price = max(avg_entry, anchor) if anchor else avg_entry
    exit_fee = max(
        D(0),
        decimal(rules.get('maker_fee_rate', '0')),
        decimal(rules.get('taker_fee_rate', '0')),
    )
    net_gain = bid * (1 - exit_fee) / ref_price - 1
    meta.update(
        tp_avg_entry=str(avg_entry),
        tp_ref_price=str(ref_price),
        tp_net_gain_pct=round(float(net_gain * 100), 4),
    )
    if net_gain < tp_net:
        meta['tp_status'] = 'BELOW_TARGET'
        return None, meta

    tick = D(1).scaleb(-int(rules['quote_scale']))
    price = max(tick, ask.quantize(tick, rounding=ROUND_UP))
    reserve = fee_reserve(rules)
    min_quote = decimal(rules['min_quote_value'])
    max_quote = decimal(rules.get('max_quote_value', '100000'))
    max_base = decimal(rules['max_base_amount']) if 'max_base_amount' in rules else D('Infinity')
    sellable_max = floor(min(base / reserve, max_quote / price, max_base), rules['base_scale'])
    if sellable_max <= 0 or sellable_max * price < min_quote:
        meta['tp_status'] = 'BELOW_MINIMUM'
        return None, meta

    target = floor(sellable_max * sell_frac, rules['base_scale'])
    if target <= 0 or target * price < min_quote:
        target = sellable_max
    else:
        remaining_base = base - target
        if 0 < remaining_base * bid < min_quote:
            # Avoid stranding unsellable dust below exchange minimum.
            target = sellable_max

    payload = valid_order({
        'asset_pair_name': rules.get('name', pair or PAIR),
        'side': 'ASK',
        'type': 'LIMIT',
        'price': str(price),
        'amount': str(target),
        'immediate_or_cancel': False,
        'post_only': True,
    }, rules)
    if not payload:
        meta['tp_status'] = 'INVALID_ORDER'
        return None, meta

    meta.update(
        tp_status='TRIGGERED',
        risk_reason='PARTIAL_TAKE_PROFIT',
        proposed_price=payload['price'],
        proposed_amount=payload['amount'],
        proposed_quote_usdt=str(decimal(payload['price']) * decimal(payload['amount'])),
        order_style='RISK_POST_ONLY_TAKE_PROFIT',
        order_lifetime='UNTIL_NEXT_DECISION',
    )
    return payload, meta
