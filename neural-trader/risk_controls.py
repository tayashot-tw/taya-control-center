"""Pure position-cap, partial take-profit, trailing profit-lock, and stop-loss risk controls.

Independent of the neural decoder. Invalid configuration fails closed.
Never places naked market orders; risk exits start as passive post-only asks and may
escalate to slippage-capped marketable limits (stop-loss immediately, trailing/TP after timeout).
"""
from decimal import Decimal, ROUND_UP
import json

from bigone_client import D, PAIR, decimal, fee_reserve, floor, sizing_bounds, valid_order

RISK_EXIT_REASONS = ('PARTIAL_TAKE_PROFIT', 'TRAILING_PROFIT_LOCK', 'STOP_LOSS')

DEFAULT = {
    'enabled': True,
    'max_position_fraction': '0.65',
    'take_profit_net_pct': '0.03',
    'take_profit_sell_fraction': '0.5',
    'trailing_arm_net_pct': '0.06',
    'trailing_drawdown_pct': '0.035',
    'trailing_hysteresis_pct': '0.01',
    'trailing_min_net_pct': '0.01',
    'trailing_sell_fraction': '1.0',
    'stop_loss_net_pct': '0.06',
    'stop_loss_sell_fraction': '1.0',
    'risk_escalate_seconds': 60,
    'risk_max_slippage_pct': '0.0015',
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
    trail_arm = Decimal(str(result['trailing_arm_net_pct']))
    trail_dd = Decimal(str(result['trailing_drawdown_pct']))
    trail_hyst = Decimal(str(result['trailing_hysteresis_pct']))
    trail_min = Decimal(str(result['trailing_min_net_pct']))
    trail_frac = Decimal(str(result['trailing_sell_fraction']))
    sl_net = Decimal(str(result['stop_loss_net_pct']))
    sl_frac = Decimal(str(result['stop_loss_sell_fraction']))
    esc_sec = int(result['risk_escalate_seconds'])
    max_slip = Decimal(str(result['risk_max_slippage_pct']))
    if not cap.is_finite() or not D(0) <= cap <= D(1):
        raise ValueError('單幣倉位上限超出範圍（需介於 0–1）')
    if not tp.is_finite() or not D(0) <= tp <= D(5):
        raise ValueError('分批停利門檻超出範圍（需介於 0–5）')
    if not frac.is_finite() or not D(0) < frac <= D(1):
        raise ValueError('分批停利賣出比例超出範圍（需介於 0–1）')
    if not trail_arm.is_finite() or not D(0) <= trail_arm <= D(5):
        raise ValueError('移動止盈啟動門檻超出範圍（需介於 0–5）')
    if not trail_dd.is_finite() or not D(0) <= trail_dd < D(1):
        raise ValueError('移動止盈回撤門檻超出範圍（需介於 0–1）')
    if trail_dd == 0:
        trail_hyst = D(0)
    if not trail_hyst.is_finite() or not D(0) <= trail_hyst <= trail_dd:
        raise ValueError('移動止盈遲滯區間超出範圍（需介於 0 至回撤門檻）')
    if not trail_min.is_finite() or not D(0) <= trail_min <= D(5):
        raise ValueError('移動止盈最低淨利超出範圍（需介於 0–5）')
    if not trail_frac.is_finite() or not D(0) < trail_frac <= D(1):
        raise ValueError('移動止盈賣出比例超出範圍（需介於 0–1）')
    if not sl_net.is_finite() or not D(0) <= sl_net < D(1):
        raise ValueError('停損門檻超出範圍（需介於 0–1）')
    if not sl_frac.is_finite() or not D(0) < sl_frac <= D(1):
        raise ValueError('停損賣出比例超出範圍（需介於 0–1）')
    if esc_sec < 0 or esc_sec > 3600:
        raise ValueError('風控升格逾時秒數超出範圍（需介於 0–3600）')
    if not max_slip.is_finite() or not D(0) <= max_slip <= D('0.02'):
        raise ValueError('風控限價最大滑價保護超出範圍（需介於 0–0.02）')
    return {
        'enabled': result['enabled'],
        'max_position_fraction': str(cap),
        'take_profit_net_pct': str(tp),
        'take_profit_sell_fraction': str(frac),
        'trailing_arm_net_pct': str(trail_arm),
        'trailing_drawdown_pct': str(trail_dd),
        'trailing_hysteresis_pct': str(trail_hyst),
        'trailing_min_net_pct': str(trail_min),
        'trailing_sell_fraction': str(trail_frac),
        'stop_loss_net_pct': str(sl_net),
        'stop_loss_sell_fraction': str(sl_frac),
        'risk_escalate_seconds': esc_sec,
        'risk_max_slippage_pct': str(max_slip),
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


def update_position_peak(memory, base, bid):
    """Track highest observed bid while holding a position; reset when flat."""
    base = decimal(base)
    bid = decimal(bid)
    if base <= 0:
        memory['peak_bid_price'] = None
        return None
    if bid <= 0:
        return decimal(memory['peak_bid_price']) if memory.get('peak_bid_price') else None
    candidates = [bid]
    if memory.get('peak_bid_price'):
        candidates.append(decimal(memory['peak_bid_price']))
    if memory.get('tp_anchor_price'):
        candidates.append(decimal(memory['tp_anchor_price']))
    peak = max(candidates)
    memory['peak_bid_price'] = str(peak)
    return peak


def record_position_cost(memory, prev_base, prev_cash, base_after, cash_after, intent=None):
    """Maintain weighted-average cost basis, take-profit anchor, and peak bid on confirmed fills."""
    prev_base = decimal(prev_base)
    prev_cash = decimal(prev_cash)
    base_after = decimal(base_after)
    cash_after = decimal(cash_after)
    db = base_after - prev_base
    dq = cash_after - prev_cash

    if base_after <= 0:
        memory['cost_basis_usdt'] = '0'
        memory['tp_anchor_price'] = None
        memory['peak_bid_price'] = None
        return

    if db > 0 and dq < 0:
        prev_cost = effective_cost_basis(memory, prev_base) or D(0)
        new_cost = prev_cost + (-dq)
        memory['cost_basis_usdt'] = str(new_cost)
        if prev_base <= 0:
            memory['tp_anchor_price'] = None
            memory['peak_bid_price'] = None
        elif memory.get('tp_anchor_price'):
            old_anchor = decimal(memory['tp_anchor_price'])
            buy_px = (-dq) / db
            if buy_px < old_anchor:
                new_avg = new_cost / base_after
                blended = (prev_base * old_anchor + db * buy_px) / base_after
                memory['tp_anchor_price'] = str(max(new_avg, blended))
        return

    if db < 0 and dq > 0:
        prev_cost = effective_cost_basis(memory, prev_base)
        if prev_cost is not None and prev_base > 0:
            memory['cost_basis_usdt'] = str(prev_cost * (base_after / prev_base))
        if intent and intent.get('risk_reason') == 'PARTIAL_TAKE_PROFIT':
            px = decimal(intent['payload']['price'])
            old = decimal(memory['tp_anchor_price']) if memory.get('tp_anchor_price') else D(0)
            memory['tp_anchor_price'] = str(max(px, old))
            old_peak = decimal(memory['peak_bid_price']) if memory.get('peak_bid_price') else D(0)
            memory['peak_bid_price'] = str(max(px, old_peak))
        elif intent and intent.get('risk_reason') in ('TRAILING_PROFIT_LOCK', 'STOP_LOSS'):
            px = decimal(intent['payload']['price'])
            memory['peak_bid_price'] = str(px)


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


def _build_passive_ask(pair, base, bid, ask, rules, sell_frac, *, marketable=False, max_slippage_pct=D('0.0015')):
    """Build a risk-exit limit ASK (passive post-only at ask, or slippage-capped marketable at bid)."""
    q_scale = int(rules['quote_scale'])
    tick = D(1).scaleb(-q_scale)
    if marketable:
        slip = max(D(0), min(D('0.02'), decimal(max_slippage_pct)))
        raw_px = floor(bid * (1 - slip), q_scale)
        price = max(tick, min(ask, raw_px))
    else:
        price = max(tick, ask.quantize(tick, rounding=ROUND_UP))
    reserve = fee_reserve(rules)
    min_quote = decimal(rules['min_quote_value'])
    max_quote = decimal(rules.get('max_quote_value', '100000'))
    max_base = decimal(rules['max_base_amount']) if 'max_base_amount' in rules else D('Infinity')
    sellable_max = floor(min(base / reserve, max_quote / price, max_base), rules['base_scale'])
    if sellable_max <= 0 or sellable_max * price < min_quote:
        return None, 'BELOW_MINIMUM'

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
        'post_only': not marketable,
    }, rules)
    if not payload:
        return None, 'INVALID_ORDER'
    return payload, 'OK'


def _should_escalate(pending_intent, risk_reason, now, policy):
    if not pending_intent or pending_intent.get('risk_reason') != risk_reason:
        return False
    esc_sec = int(policy.get('risk_escalate_seconds', DEFAULT['risk_escalate_seconds']))
    created = pending_intent.get('created')
    if now is None or created is None:
        return False
    return (float(now) - float(created)) >= esc_sec


def plan_take_profit(pair, memory, base, bid, ask, rules, policy, *, pending_intent=None, now=None):
    """Build a passive (or timeout-escalated slippage-capped) partial SELL when net gain exceeds threshold."""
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

    marketable = _should_escalate(pending_intent, 'PARTIAL_TAKE_PROFIT', now, policy)
    max_slip = decimal(policy.get('risk_max_slippage_pct', DEFAULT['risk_max_slippage_pct']))
    payload, status = _build_passive_ask(
        pair, base, bid, ask, rules, sell_frac, marketable=marketable, max_slippage_pct=max_slip)
    if not payload:
        meta['tp_status'] = status
        return None, meta

    meta.update(
        tp_status='TRIGGERED',
        risk_reason='PARTIAL_TAKE_PROFIT',
        proposed_price=payload['price'],
        proposed_amount=payload['amount'],
        proposed_quote_usdt=str(decimal(payload['price']) * decimal(payload['amount'])),
        order_style='RISK_MARKETABLE_TAKE_PROFIT' if marketable else 'RISK_POST_ONLY_TAKE_PROFIT',
        order_lifetime='UNTIL_NEXT_DECISION',
    )
    return payload, meta


def plan_risk_exit(pair, memory, base, bid, ask, rules, policy, *, pending_intent=None, now=None):
    """Unified risk exit planner (R13):
    1. Partial take-profit (starts passive, escalates to slippage-capped marketable after timeout)
    2. Trailing profit lock (with hysteresis band to prevent boundary cancel/requeue churn,
       and slippage-capped marketable escalation after timeout)
    3. Hard stop-loss (immediate slippage-capped marketable limit, never a naked market order)
    """
    tp_payload, meta = plan_take_profit(
        pair, memory, base, bid, ask, rules, policy, pending_intent=pending_intent, now=now)
    meta.setdefault('risk_peak_bid', None)
    meta.setdefault('risk_peak_net_pct', None)
    meta.setdefault('risk_pullback_pct', None)
    meta.setdefault('risk_curr_net_pct', None)
    meta['risk_exit_status'] = 'NONE'

    if tp_payload is not None:
        meta['risk_exit_status'] = 'TRIGGERED_TP'
        return tp_payload, meta
    if not policy or not policy.get('enabled'):
        return None, meta

    base_d, bid_d, ask_d = decimal(base), decimal(bid), decimal(ask)
    if base_d <= 0 or bid_d <= 0 or ask_d < bid_d:
        return None, meta
    if ask_d > bid_d * D('1.01'):
        meta['risk_exit_status'] = 'WIDE_SPREAD'
        return None, meta
    cost_basis = effective_cost_basis(memory, base_d)
    if cost_basis is None or cost_basis <= 0:
        return None, meta

    avg_entry = cost_basis / base_d
    exit_fee = max(
        D(0),
        decimal(rules.get('maker_fee_rate', '0')),
        decimal(rules.get('taker_fee_rate', '0')),
    )
    curr_net = bid_d * (1 - exit_fee) / avg_entry - 1
    peak_candidates = [bid_d]
    if memory.get('peak_bid_price'):
        peak_candidates.append(decimal(memory['peak_bid_price']))
    if memory.get('tp_anchor_price'):
        peak_candidates.append(decimal(memory['tp_anchor_price']))
    peak_bid = max(peak_candidates)
    peak_net = peak_bid * (1 - exit_fee) / avg_entry - 1
    pullback = (peak_bid - bid_d) / peak_bid if peak_bid > 0 else D(0)

    meta.update(
        risk_peak_bid=str(peak_bid),
        risk_peak_net_pct=round(float(peak_net * 100), 4),
        risk_pullback_pct=round(float(pullback * 100), 4),
        risk_curr_net_pct=round(float(curr_net * 100), 4),
    )

    max_slip = decimal(policy.get('risk_max_slippage_pct', DEFAULT['risk_max_slippage_pct']))
    trail_arm = decimal(policy.get('trailing_arm_net_pct', '0'))
    trail_dd = decimal(policy.get('trailing_drawdown_pct', '0'))
    trail_hyst = decimal(policy.get('trailing_hysteresis_pct', DEFAULT['trailing_hysteresis_pct']))
    trail_min = decimal(policy.get('trailing_min_net_pct', '0'))
    trail_frac = decimal(policy.get('trailing_sell_fraction', '1.0'))
    active_trailing = bool(pending_intent and pending_intent.get('risk_reason') == 'TRAILING_PROFIT_LOCK')
    effective_dd = max(D(0), trail_dd - trail_hyst) if active_trailing else trail_dd
    if trail_arm > 0 and trail_dd > 0 and peak_net >= trail_arm:
        meta['risk_exit_status'] = 'TRAILING_ARMED'
        if pullback >= effective_dd and curr_net >= trail_min:
            marketable = _should_escalate(pending_intent, 'TRAILING_PROFIT_LOCK', now, policy)
            payload, status = _build_passive_ask(
                pair, base_d, bid_d, ask_d, rules, trail_frac,
                marketable=marketable, max_slippage_pct=max_slip)
            if payload is not None:
                meta.update(
                    risk_exit_status='TRIGGERED_TRAILING',
                    risk_reason='TRAILING_PROFIT_LOCK',
                    proposed_price=payload['price'],
                    proposed_amount=payload['amount'],
                    proposed_quote_usdt=str(decimal(payload['price']) * decimal(payload['amount'])),
                    order_style='RISK_MARKETABLE_TRAILING_LOCK' if marketable else 'RISK_POST_ONLY_TRAILING_LOCK',
                    order_lifetime='UNTIL_NEXT_DECISION',
                )
                return payload, meta
            meta['risk_exit_status'] = f'TRAILING_{status}'

    sl_net = decimal(policy.get('stop_loss_net_pct', '0'))
    sl_frac = decimal(policy.get('stop_loss_sell_fraction', '1.0'))
    if sl_net > 0 and curr_net <= -sl_net:
        # Stop-loss uses immediate slippage-capped marketable limit so crashes never strand a passive ask.
        payload, status = _build_passive_ask(
            pair, base_d, bid_d, ask_d, rules, sl_frac,
            marketable=True, max_slippage_pct=max_slip)
        if payload is not None:
            meta.update(
                risk_exit_status='TRIGGERED_STOP_LOSS',
                risk_reason='STOP_LOSS',
                proposed_price=payload['price'],
                proposed_amount=payload['amount'],
                proposed_quote_usdt=str(decimal(payload['price']) * decimal(payload['amount'])),
                order_style='RISK_MARKETABLE_STOP_LOSS',
                order_lifetime='UNTIL_NEXT_DECISION',
            )
            return payload, meta
        meta['risk_exit_status'] = f'SL_{status}'

    return None, meta
