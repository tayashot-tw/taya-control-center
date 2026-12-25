"""Unit tests for pure position-cap and fee-aware partial take-profit controls."""
import json
from pathlib import Path
import tempfile
import unittest

from bigone_client import D, decimal
import portfolio as pf
import risk_controls
import trade_runner


KAS_RULES = {
    'name': 'KAS-USDT',
    'base_scale': 2,
    'quote_scale': 5,
    'min_quote_value': '1',
    'max_quote_value': '100000',
    'min_base_amount': '1',
    'maker_fee_rate': '0.002',
    'taker_fee_rate': '0.002',
    'fee_source': 'test',
}


def rising_bars(start=D('0.02100'), step=D('0.00002'), count=65):
    bars = []
    px = start
    for i in range(count):
        bars.append({
            'time': f'2026-12-25T15:{i % 60:02d}:00Z',
            'open': str(px),
            'high': str(px + step),
            'low': str(px - step),
            'close': str(px + step),
            'volume': '1000',
        })
        px += step
    return bars


class RiskControlsTest(unittest.TestCase):
    def test_validate_and_load_fail_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / 'risk-controls.json'
            self.assertEqual(risk_controls.load(p), risk_controls.DEFAULT)
            p.write_text(json.dumps({
                'enabled': True,
                'max_position_fraction': '0.60',
                'take_profit_net_pct': '0.025',
                'take_profit_sell_fraction': '0.5',
            }), encoding='utf-8')
            loaded = risk_controls.load(p)
            self.assertEqual(loaded['max_position_fraction'], '0.60')
            self.assertEqual(loaded['take_profit_net_pct'], '0.025')
            for bad in (
                {'enabled': 'yes'},
                {'max_position_fraction': '1.2'},
                {'max_position_fraction': '-0.1'},
                {'take_profit_net_pct': '-0.01'},
                {'take_profit_sell_fraction': '0'},
                {'take_profit_sell_fraction': '1.5'},
            ):
                with self.assertRaises(ValueError):
                    risk_controls.validate(bad)

    def test_position_cap_trims_and_vetoes_buy_without_blocking_sell(self):
        policy = risk_controls.validate({'enabled': True, 'max_position_fraction': '0.65'})
        # Total equity 30 USDT -> cap 19.5 USDT. Current base 500 @ 0.02 = 10 USDT -> headroom 9.5 USDT.
        payload = {
            'asset_pair_name': 'KAS-USDT', 'side': 'BID', 'type': 'LIMIT',
            'price': '0.02000', 'amount': '700.00', 'immediate_or_cancel': False, 'post_only': True,
        }
        trimmed, why, meta = risk_controls.apply_position_cap(
            payload, D('500'), D('0.02000'), D('30'), KAS_RULES, policy)
        self.assertEqual(why, '')
        self.assertTrue(meta['position_capped'])
        self.assertEqual(trimmed['amount'], '475.00')
        self.assertLessEqual(decimal(trimmed['amount']) * decimal(trimmed['price']), D('9.50'))

        # Already at 20 USDT (> 19.5 USDT cap) -> BUY vetoed cleanly.
        vetoed, why2, meta2 = risk_controls.apply_position_cap(
            payload, D('1000'), D('0.02000'), D('30'), KAS_RULES, policy)
        self.assertIsNone(vetoed)
        self.assertTrue(meta2['position_cap_veto'])
        self.assertIn('65%', why2)

        # SELL is never blocked by position cap.
        sell_payload = {**payload, 'side': 'ASK', 'amount': '500.00'}
        same, why3, meta3 = risk_controls.apply_position_cap(
            sell_payload, D('1000'), D('0.02000'), D('30'), KAS_RULES, policy)
        self.assertEqual(same, sell_payload)
        self.assertEqual(why3, '')
        self.assertFalse(meta3['position_cap_veto'])

    def test_rank_backward_compatible_and_enforces_cap(self):
        decision = {
            'side': 'BUY', 'allocation_fraction': 0.9, 'limit_offset_bps': 5,
            'evidence_confidence': 0.95, 'sizing_strength': 0.9, 'trade_constraints': None,
        }
        bars = rising_bars()
        quote = (D('0.02230'), D('0.02231'), D('200'))
        # Without risk_policy: legacy behavior untouched.
        row_old, payload_old, _ = pf.rank(decision, D('1000'), D('10'), quote, KAS_RULES, bars)
        self.assertNotIn('65%', row_old['reason'])
        # With 65% risk_policy (1000 * 0.02230 = 22.30 / 32.30 = 69% > 65%): vetoed by cap.
        row_cap, payload_cap, meta_cap = pf.rank(
            decision, D('1000'), D('10'), quote, KAS_RULES, bars,
            total_equity=D('32.30'), risk_policy=risk_controls.DEFAULT)
        self.assertIsNone(payload_cap)
        self.assertFalse(row_cap['eligible'])
        self.assertTrue(meta_cap['position_cap_veto'])
        self.assertIn('已達單幣倉位上限', row_cap['reason'])

    def test_cost_basis_bootstrap_and_tiered_partial_take_profit(self):
        # Exact current live KAS ledger shape (pre-upgrade: only negative flow, no cost_basis_usdt).
        state = {
            'pair': 'PAXG-USDT', 'base': '0', 'cash': '4.16486614776',
            'capital_epoch': 5, 'positions': {'KAS': '1153.69798'},
            'tracks': {'KAS-USDT': {'base': '1153.69798', 'flow': '-25.87864860000', 'capital_epoch': 5}},
        }
        mem = pf.track(state, 'KAS-USDT')
        cost = risk_controls.effective_cost_basis(mem, D('1153.69798'))
        self.assertEqual(cost, D('25.87864860000'))

        # Below +3% net (avg ~0.022431 -> need >= 0.023150): must NOT trigger.
        p0, m0 = risk_controls.plan_take_profit(
            'KAS-USDT', mem, D('1153.69798'), D('0.02300'), D('0.02305'), KAS_RULES, risk_controls.DEFAULT)
        self.assertIsNone(p0)
        self.assertEqual(m0['tp_status'], 'BELOW_TARGET')

        # Wide spread (>1%) must NOT trigger even when profitable.
        pw, mw = risk_controls.plan_take_profit(
            'KAS-USDT', mem, D('1153.69798'), D('0.02434'), D('0.02500'), KAS_RULES, risk_controls.DEFAULT)
        self.assertIsNone(pw)
        self.assertEqual(mw['tp_status'], 'WIDE_SPREAD')

        # Live profitable quote (bid 0.02434, ask 0.02440 -> +8.3% net): triggers passive post_only 50% sell.
        p1, m1 = risk_controls.plan_take_profit(
            'KAS-USDT', mem, D('1153.69798'), D('0.02434'), D('0.02440'), KAS_RULES, risk_controls.DEFAULT)
        self.assertIsNotNone(p1)
        self.assertEqual(p1['side'], 'ASK')
        self.assertTrue(p1['post_only'])
        self.assertFalse(p1['immediate_or_cancel'])
        self.assertEqual(p1['price'], '0.02440')
        self.assertEqual(m1['risk_reason'], 'PARTIAL_TAKE_PROFIT')
        qty1 = decimal(p1['amount'])
        self.assertTrue(D('560') < qty1 < D('580'))

        # Simulate confirmed fill of that TP order (with NO neural origin -> no fill_memory pollution!).
        intent = {'payload': p1, 'risk_reason': 'PARTIAL_TAKE_PROFIT'}
        new_base = D('1153.69798') - qty1
        proceeds = qty1 * D('0.02440') * D('0.998')
        new_cash = decimal(state['cash']) + proceeds
        pf.position_update(state, 'KAS-USDT', new_base, new_cash, intent)
        self.assertEqual(mem.get('unscored_fills', []), [])
        self.assertEqual(mem['tp_anchor_price'], '0.02440')

        # Immediately next cycle at SAME price: must NOT re-trigger because tp_anchor_price is 0.02440!
        p2, m2 = risk_controls.plan_take_profit(
            'KAS-USDT', mem, new_base, D('0.02434'), D('0.02440'), KAS_RULES, risk_controls.DEFAULT)
        self.assertIsNone(p2)
        self.assertEqual(m2['tp_status'], 'BELOW_TARGET')
        self.assertEqual(m2['tp_ref_price'], '0.02440')

        # Climb another +3.5% above 0.02440 (0.02530): triggers 2nd tier!
        p3, m3 = risk_controls.plan_take_profit(
            'KAS-USDT', mem, new_base, D('0.02530'), D('0.02535'), KAS_RULES, risk_controls.DEFAULT)
        self.assertIsNotNone(p3)
        self.assertEqual(m3['tp_status'], 'TRIGGERED')

    def test_dust_guard_exits_full_small_position(self):
        mem = {'cost_basis_usdt': '1.20'}
        # Base = 70 KAS @ 0.022 = 1.54 USDT (+28% net). Selling half leaves 0.77 USDT (< 1 USDT min) -> sell all sellable.
        payload, meta = risk_controls.plan_take_profit(
            'KAS-USDT', mem, D('70'), D('0.02200'), D('0.02205'), KAS_RULES, risk_controls.DEFAULT)
        self.assertIsNotNone(payload)
        self.assertEqual(meta['tp_status'], 'TRIGGERED')
        # sellable_max = floor(70 / 1.01, 2) = 69.30
        self.assertEqual(payload['amount'], '69.30')

    def test_unknown_cost_basis_fails_closed(self):
        mem = {'flow': '5.0'}  # positive flow, no cost_basis_usdt -> unknown cost
        payload, meta = risk_controls.plan_take_profit(
            'KAS-USDT', mem, D('100'), D('0.03000'), D('0.03005'), KAS_RULES, risk_controls.DEFAULT)
        self.assertIsNone(payload)
        self.assertEqual(meta['tp_status'], 'NO_COST_BASIS')

    def test_pending_policy_handles_tp_and_position_cap(self):
        tp_intent = {
            'payload': {'asset_pair_name': 'KAS-USDT', 'side': 'ASK', 'price': '0.02440', 'amount': '571.13'},
            'remaining_amount': '571.13',
            'risk_reason': 'PARTIAL_TAKE_PROFIT',
        }
        # Price drops below TP threshold -> cancel stale TP ask.
        dec_drop = {'side': 'HOLD', 'risk_reason': None}
        self.assertEqual(trade_runner.pending_policy(tp_intent, dec_drop, None, 5), 'CANCEL')
        self.assertEqual(dec_drop['cancel_reason'], 'TP_BELOW_THRESHOLD')

        # Still valid TP within 1 tick -> keep queue priority.
        dec_keep = {'side': 'SELL', 'risk_reason': 'PARTIAL_TAKE_PROFIT', 'maker_fee_rate': '0.002'}
        same_payload = {'asset_pair_name': 'KAS-USDT', 'side': 'ASK', 'price': '0.02441', 'amount': '571.13'}
        self.assertEqual(trade_runner.pending_policy(tp_intent, dec_keep, same_payload, 5), 'KEEP')

        # Pending BID now vetoed by position cap -> cancel.
        bid_intent = {
            'payload': {'asset_pair_name': 'KAS-USDT', 'side': 'BID', 'price': '0.02200', 'amount': '100.00'},
            'remaining_amount': '100.00',
        }
        dec_cap = {'side': 'BUY', 'position_cap_veto': True}
        self.assertEqual(trade_runner.pending_policy(bid_intent, dec_cap, None, 5), 'CANCEL')
        self.assertEqual(dec_cap['cancel_reason'], 'ABOVE_POSITION_CAP')

    def test_full_exit_resets_cost_and_anchor(self):
        state = {
            'pair': 'PAXG-USDT', 'base': '0', 'cash': '10',
            'capital_epoch': 1, 'positions': {'KAS': '100'},
            'tracks': {'KAS-USDT': {'base': '100', 'cost_basis_usdt': '2.0', 'tp_anchor_price': '0.025'}},
        }
        pf.position_update(state, 'KAS-USDT', D('0'), D('12.5'))
        mem = pf.track(state, 'KAS-USDT')
        self.assertEqual(mem['cost_basis_usdt'], '0')
        self.assertIsNone(mem['tp_anchor_price'])


if __name__ == '__main__':
    unittest.main()
