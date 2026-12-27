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
            'tracks': {'KAS-USDT': {
                'base': '100', 'cost_basis_usdt': '2.0',
                'tp_anchor_price': '0.025', 'peak_bid_price': '0.026',
            }},
        }
        pf.position_update(state, 'KAS-USDT', D('0'), D('12.5'))
        mem = pf.track(state, 'KAS-USDT')
        self.assertEqual(mem['cost_basis_usdt'], '0')
        self.assertIsNone(mem['tp_anchor_price'])
        self.assertIsNone(mem['peak_bid_price'])

    def test_lower_price_addon_recomputes_tp_anchor_instead_of_staying_stuck(self):
        state = {
            'pair': 'PAXG-USDT', 'base': '0', 'cash': '20',
            'capital_epoch': 5, 'positions': {'KAS': '500'},
            'tracks': {'KAS-USDT': {
                'base': '500', 'cost_basis_usdt': '11.20',
                'tp_anchor_price': '0.02432', 'peak_bid_price': '0.02467',
            }},
        }
        # Buy 500 more KAS at 0.02000 (10 USDT) -> blended avg_entry = 21.20 / 1000 = 0.02120.
        # Old anchor 0.02432 blends to (500*0.02432 + 500*0.02000)/1000 = 0.02216!
        pf.position_update(state, 'KAS-USDT', D('1000'), D('10'))
        mem = pf.track(state, 'KAS-USDT')
        self.assertEqual(decimal(mem['tp_anchor_price']), D('0.02216'))
        # Rebound to 0.02350 (+5.8% above blended anchor 0.02216, still below old 0.02432) now triggers TP!
        payload, meta = risk_controls.plan_risk_exit(
            'KAS-USDT', mem, D('1000'), D('0.02350'), D('0.02355'), KAS_RULES, risk_controls.DEFAULT)
        self.assertIsNotNone(payload)
        self.assertEqual(meta['risk_reason'], 'PARTIAL_TAKE_PROFIT')
        self.assertEqual(meta['risk_exit_status'], 'TRIGGERED_TP')

    def test_trailing_profit_lock_arms_and_triggers_on_pullback(self):
        # Exact live KAS shape: 582.57 KAS, avg_entry ~0.022431, tp_anchor 0.02432 (+8.2% net >= 6% arm).
        mem = {
            'base': '582.56798', 'cost_basis_usdt': '13.0676072',
            'tp_anchor_price': '0.02432',
        }
        # Current bid 0.02406: pullback from 0.02432 is 1.07% (< 3.5%) -> ARMED, NOT triggered.
        risk_controls.update_position_peak(mem, D('582.56798'), D('0.02406'))
        self.assertEqual(mem['peak_bid_price'], '0.02432')
        p_hold, m_hold = risk_controls.plan_risk_exit(
            'KAS-USDT', mem, D('582.56798'), D('0.02406'), D('0.02412'), KAS_RULES, risk_controls.DEFAULT)
        self.assertIsNone(p_hold)
        self.assertEqual(m_hold['risk_exit_status'], 'TRAILING_ARMED')

        # Pullback to 0.02345 (3.58% below 0.02432, still +4.33% net >= +1% min) -> triggers passive post_only ASK!
        p_tr, m_tr = risk_controls.plan_risk_exit(
            'KAS-USDT', mem, D('582.56798'), D('0.02345'), D('0.02350'), KAS_RULES, risk_controls.DEFAULT)
        self.assertIsNotNone(p_tr)
        self.assertTrue(p_tr['post_only'])
        self.assertEqual(p_tr['side'], 'ASK')
        self.assertEqual(p_tr['price'], '0.02350')
        self.assertEqual(m_tr['risk_reason'], 'TRAILING_PROFIT_LOCK')
        self.assertEqual(m_tr['risk_exit_status'], 'TRIGGERED_TRAILING')

    def test_stop_loss_triggers_below_threshold_and_respects_wide_spread(self):
        mem = {'base': '500', 'cost_basis_usdt': '10.00'}  # avg_entry = 0.02000
        # -5.2% net (0.01900): above -6.0% stop-loss -> hold.
        p1, m1 = risk_controls.plan_risk_exit(
            'KAS-USDT', mem, D('500'), D('0.01900'), D('0.01905'), KAS_RULES, risk_controls.DEFAULT)
        self.assertIsNone(p1)
        self.assertEqual(m1['risk_exit_status'], 'NONE')

        # -6.4% net (0.01875) with wide spread (>1%) -> fail closed!
        pw, mw = risk_controls.plan_risk_exit(
            'KAS-USDT', mem, D('500'), D('0.01875'), D('0.01920'), KAS_RULES, risk_controls.DEFAULT)
        self.assertIsNone(pw)
        self.assertEqual(mw['risk_exit_status'], 'WIDE_SPREAD')

        # -6.4% net (0.01875) normal spread -> triggers slippage-capped marketable STOP_LOSS (never naked market)!
        p2, m2 = risk_controls.plan_risk_exit(
            'KAS-USDT', mem, D('500'), D('0.01875'), D('0.01880'), KAS_RULES, risk_controls.DEFAULT)
        self.assertIsNotNone(p2)
        self.assertFalse(p2['post_only'])
        self.assertFalse(p2['immediate_or_cancel'])
        self.assertEqual(p2['type'], 'LIMIT')
        self.assertEqual(p2['price'], '0.01872')  # floor(0.01875 * (1 - 0.0015), 5)
        self.assertEqual(m2['risk_reason'], 'STOP_LOSS')
        self.assertEqual(m2['risk_exit_status'], 'TRIGGERED_STOP_LOSS')
        self.assertEqual(m2['order_style'], 'RISK_MARKETABLE_STOP_LOSS')

    def test_r13_trailing_hysteresis_escalation_and_reprice_down(self):
        # Exact 2026-12-27 morning KAS scenario: peak=0.02494, tp_anchor=0.02432, cost=13.0676 / 582.56798.
        mem = {
            'base': '582.56798', 'cost_basis_usdt': '13.0676072',
            'tp_anchor_price': '0.02432', 'peak_bid_price': '0.02494',
        }
        # 1) Initial trigger at bid=0.02401 / ask=0.02410 (pb=3.73% >= 3.5%) -> passive post_only @ 0.02410
        p0, m0 = risk_controls.plan_risk_exit(
            'KAS-USDT', mem, D('582.56798'), D('0.02401'), D('0.02410'), KAS_RULES, risk_controls.DEFAULT,
            pending_intent=None, now=1000.0)
        self.assertIsNotNone(p0)
        self.assertTrue(p0['post_only'])
        self.assertEqual(p0['price'], '0.02410')

        # 2) Tiny 1-tick bounce to bid=0.02407 (pb=3.49%, inside 2.5%-3.5% hysteresis band) -> stays TRIGGERED!
        pending = {'payload': p0, 'remaining_amount': p0['amount'], 'risk_reason': 'TRAILING_PROFIT_LOCK', 'created': 1000.0}
        p_hyst, m_hyst = risk_controls.plan_risk_exit(
            'KAS-USDT', mem, D('582.56798'), D('0.02407'), D('0.02410'), KAS_RULES, risk_controls.DEFAULT,
            pending_intent=pending, now=1020.0)
        self.assertIsNotNone(p_hyst)
        self.assertEqual(m_hyst['risk_exit_status'], 'TRIGGERED_TRAILING')

        # 3) Ask drops from 0.02410 -> 0.02408 (even within 0.2% maker fee!) -> pending_policy MUST REPRICE DOWN!
        p_down, _ = risk_controls.plan_risk_exit(
            'KAS-USDT', mem, D('582.56798'), D('0.02401'), D('0.02408'), KAS_RULES, risk_controls.DEFAULT,
            pending_intent=pending, now=1030.0)
        self.assertEqual(p_down['price'], '0.02408')
        dec_down = {'side': 'SELL', 'risk_reason': 'TRAILING_PROFIT_LOCK', 'maker_fee_rate': '0.002'}
        self.assertEqual(trade_runner.pending_policy(pending, dec_down, p_down, 5), 'CANCEL')
        self.assertEqual(dec_down['cancel_reason'], 'RISK_REPRICE_DOWN')

        # 4) After >= 60s unfilled -> escalates to slippage-capped marketable limit (post_only=False)!
        p_esc, m_esc = risk_controls.plan_risk_exit(
            'KAS-USDT', mem, D('582.56798'), D('0.02401'), D('0.02410'), KAS_RULES, risk_controls.DEFAULT,
            pending_intent=pending, now=1065.0)
        self.assertIsNotNone(p_esc)
        self.assertFalse(p_esc['post_only'])
        self.assertEqual(p_esc['price'], '0.02397')  # floor(0.02401 * 0.9985, 5)
        self.assertEqual(m_esc['order_style'], 'RISK_MARKETABLE_TRAILING_LOCK')
        dec_esc = {'side': 'SELL', 'risk_reason': 'TRAILING_PROFIT_LOCK', 'maker_fee_rate': '0.002'}
        self.assertEqual(trade_runner.pending_policy(pending, dec_esc, p_esc, 5), 'CANCEL')
        self.assertEqual(dec_esc['cancel_reason'], 'RISK_ESCALATE_MARKETABLE')

        # 5) Strong rebound to bid=0.02440 (pb=2.17% < 2.5%) -> clears trailing exit cleanly!
        p_clr, m_clr = risk_controls.plan_risk_exit(
            'KAS-USDT', mem, D('582.56798'), D('0.02440'), D('0.02445'), KAS_RULES, risk_controls.DEFAULT,
            pending_intent=pending, now=1070.0)
        self.assertIsNone(p_clr)
        self.assertEqual(m_clr['risk_exit_status'], 'TRAILING_ARMED')

    def test_r13_near_ask_sell_and_paxg_hourly_swing_mode(self):
        paxg_rules = {
            'name': 'PAXG-USDT', 'base_scale': 4, 'quote_scale': 2,
            'min_quote_value': '1', 'max_quote_value': '500000',
            'maker_fee_rate': '0.002', 'taker_fee_rate': '0.002',
        }
        # Quiet 1m bars (0.01% range, so 15m move << 0.52% cost), but sustained 4h gold swing (~+0.8%/4h)!
        bars = [{'close': '3600.00', 'low': '3597.00'} for _ in range(61)]
        hourly = [{'close': f'{3440 + i * 7.5:.2f}'} for i in range(25)]  # ~+30 USD / 4h (~+0.84%)
        dec = {
            'side': 'BUY', 'evidence_confidence': 0.9, 'directional_strength': 0.8,
            'allocation_fraction': 0.5, 'limit_offset_bps': 10.0,
        }
        row, payload, meta = pf.rank(
            dec, D('0'), D('18.0'), (D('3620.00'), D('3622.00'), D('500')),
            paxg_rules, bars, total_equity=D('32.0'), risk_policy=risk_controls.DEFAULT, hourly_bars=hourly)
        self.assertTrue(meta['swing_mode'])
        self.assertTrue(row['eligible'])
        self.assertIsNotNone(payload)
        self.assertEqual(payload['side'], 'BID')

        # Normal SELL even when short >= 0 must stay near ask (<= spread/2 + 5 bps), NOT 66 bps away!
        sell_dec = {
            'side': 'SELL', 'evidence_confidence': 0.8, 'directional_strength': 0.7,
            'allocation_fraction': 0.5, 'limit_offset_bps': 60.0,
        }
        kas_bars = [{'close': f'{0.02400 + i * 0.000002:.6f}', 'low': f'{0.02398 + i * 0.000002:.6f}'} for i in range(61)]
        srow, spayload, smeta = pf.rank(
            sell_dec, D('500'), D('18.0'), (D('0.02410'), D('0.02416'), D('500')),
            KAS_RULES, kas_bars, total_equity=D('32.0'), risk_policy=risk_controls.DEFAULT)
        self.assertTrue(srow['eligible'])
        self.assertLessEqual(smeta['effective_offset_bps'], 20.0)
        self.assertLessEqual(decimal(spayload['price']), D('0.02418'))

    def test_pending_policy_cancels_cleared_trailing_and_stop_loss(self):
        tr_intent = {
            'payload': {'asset_pair_name': 'KAS-USDT', 'side': 'ASK', 'price': '0.02350', 'amount': '576.00'},
            'remaining_amount': '576.00',
            'risk_reason': 'TRAILING_PROFIT_LOCK',
        }
        dec = {'side': 'HOLD', 'risk_reason': None}
        self.assertEqual(trade_runner.pending_policy(tr_intent, dec, None, 5), 'CANCEL')
        self.assertEqual(dec['cancel_reason'], 'TRAILING_STOP_CLEARED')

        sl_intent = {
            'payload': {'asset_pair_name': 'KAS-USDT', 'side': 'ASK', 'price': '0.01880', 'amount': '495.00'},
            'remaining_amount': '495.00',
            'risk_reason': 'STOP_LOSS',
        }
        dec2 = {'side': 'HOLD', 'risk_reason': None}
        self.assertEqual(trade_runner.pending_policy(sl_intent, dec2, None, 5), 'CANCEL')
        self.assertEqual(dec2['cancel_reason'], 'STOP_LOSS_RECOVERED')


if __name__ == '__main__':
    unittest.main()
