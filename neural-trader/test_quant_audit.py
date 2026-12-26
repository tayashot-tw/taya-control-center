"""Unit tests for pure-Python risk metrics, bitemporal audit, and tabular regression diff."""
from decimal import Decimal
import unittest

from bigone_client import D
import quant_audit
import risk_controls


class QuantAuditTest(unittest.TestCase):
    def test_risk_metrics_resampling_and_drawdown(self):
        # 5 hourly points: 100 -> 105 -> 110 -> 99 (-10% DD) -> 108
        t0 = 1798200000.0
        pts = [
            (t0 + 0 * 3600, 100.0),
            (t0 + 1 * 3600, 105.0),
            (t0 + 2 * 3600, 110.0),
            (t0 + 3 * 3600, 99.0),
            (t0 + 4 * 3600, 108.0),
        ]
        m = quant_audit.compute_risk_metrics(pts, initial_capital=100.0, total_fees=0.5)
        self.assertEqual(m['bars_used'], 5)
        self.assertAlmostEqual(m['total_return_pct'], 8.0, places=3)
        self.assertAlmostEqual(m['max_drawdown_pct'], 10.0, places=3)
        self.assertAlmostEqual(m['fee_drag_pct'], 0.5, places=3)
        self.assertIsNotNone(m['realized_vol_annual_pct'])
        self.assertIsNotNone(m['sharpe_annual'])
        self.assertIsNotNone(m['sortino_annual'])
        self.assertAlmostEqual(m['return_to_max_dd'], 0.8, places=3)

    def test_bitemporal_audit_passes_clean_and_catches_lookahead(self):
        clean_events = [
            {
                'time': '2026-12-26T05:00:10+00:00',
                'candle': '2026-12-26T04:59:00Z',
                'decision': {
                    'worker_revision': '2.5.0-r12-risk',
                    'decision_slot': 1798261200,
                    'm15_last_time': '2026-12-26T04:45:00Z',
                    'h1_last_time': '2026-12-26T04:00:00Z',
                    'daily_last_time': '2026-12-25T00:00:00Z',
                    'external_trends': {
                        'observed_at': 1798261205.0,
                        'sources': {
                            'Binance': {'15m': {'status': 'ok', 'closed_at': 1798261200.0}},
                        },
                    },
                },
            },
            {
                'time': '2026-12-26T05:00:30+00:00',
                'candle': '2026-12-26T05:00:00Z',
                'decision': {
                    'worker_revision': '2.5.0-r12-risk',
                    'decision_slot': 1798261220,
                },
            },
        ]
        ok = quant_audit.audit_bitemporal(clean_events)
        self.assertEqual(ok['status'], 'PASS')
        self.assertEqual(ok['violations_count'], 0)

        # Inject future candle + future external bar + backwards decision slot
        bad_events = [
            {
                'time': '2026-12-26T05:00:10+00:00',
                'candle': '2026-12-26T05:05:00Z',  # 5 minutes in the future!
                'decision': {
                    'worker_revision': '2.5.0-r12-risk',
                    'decision_slot': 1798261220,
                    'external_trends': {
                        'observed_at': 1798261205.0,
                        'sources': {
                            'Binance': {'15m': {'status': 'ok', 'closed_at': 1798262100.0}},
                        },
                    },
                },
            },
            {
                'time': '2026-12-26T05:00:30+00:00',
                'candle': '2026-12-26T05:00:00Z',
                'decision': {
                    'worker_revision': '2.5.0-r12-risk',
                    'decision_slot': 1798261100,  # Backwards slot!
                },
            },
        ]
        bad = quant_audit.audit_bitemporal(bad_events)
        self.assertEqual(bad['status'], 'FAIL')
        self.assertEqual(bad['violations_by_rule']['FUTURE_CANDLE'], 1)
        self.assertEqual(bad['violations_by_rule']['FUTURE_EXTERNAL_BAR'], 1)
        self.assertEqual(bad['violations_by_rule']['NON_MONOTONIC_SLOT'], 1)

    def test_tablasco_regression_diff_and_markdown(self):
        base = [
            {'scenario': 'bull', 'pnl_usdt': 1.5443, 'max_drawdown_pct': 2.43, 'trade_count': 5},
            {'scenario': 'crash_15', 'pnl_usdt': 1.6546, 'max_drawdown_pct': 1.11, 'trade_count': 1},
        ]
        same = [
            {'scenario': 'bull', 'pnl_usdt': 1.5444, 'max_drawdown_pct': 2.43, 'trade_count': 5},
            {'scenario': 'crash_15', 'pnl_usdt': 1.6546, 'max_drawdown_pct': 1.11, 'trade_count': 1},
        ]
        # Within tolerance -> PASS
        rep_ok = quant_audit.compare_tables(base, same, tolerances={'pnl_usdt': 0.001})
        self.assertEqual(rep_ok['status'], 'PASS')
        self.assertEqual(rep_ok['changed_cells'], 0)

        # Outside tolerance -> DIFF with exact cell details
        changed = [
            {'scenario': 'bull', 'pnl_usdt': 1.5443, 'max_drawdown_pct': 2.43, 'trade_count': 5},
            {'scenario': 'crash_15', 'pnl_usdt': -0.1262, 'max_drawdown_pct': 6.55, 'trade_count': 0},
        ]
        rep_diff = quant_audit.compare_tables(base, changed, tolerances={'pnl_usdt': 0.001})
        self.assertEqual(rep_diff['status'], 'DIFF')
        self.assertEqual(rep_diff['changed_cells'], 3)
        md = quant_audit.format_diff_markdown(rep_diff)
        self.assertIn('crash_15', md)
        self.assertIn('pnl_usdt', md)

    def test_deterministic_golden_replay_r12_beats_r11_on_crash(self):
        # Deterministic -15% crash from 0.02406 (holding 582.57 KAS, avg 0.022431, anchor 0.02432)
        t0 = 1798260000.0
        quotes = []
        for i in range(60):
            bid = (D('0.02406') * (D(1) - D('0.15') * D(i) / D(59))).quantize(D('0.00001'))
            ask = (bid * D('1.0025')).quantize(D('0.00001'))
            quotes.append((t0 + i * 360.0, bid, ask))

        r11_policy = {
            **risk_controls.DEFAULT,
            'trailing_arm_net_pct': '0',
            'trailing_drawdown_pct': '0',
            'stop_loss_net_pct': '0',
        }
        res_r11 = quant_audit.replay_risk_policy(
            quotes, policy=r11_policy, start_cash=D('18.027'), start_base=D('582.56798'),
            start_cost_basis=D('13.067607'), start_anchor=D('0.02432'),
        )
        res_r12 = quant_audit.replay_risk_policy(
            quotes, policy=risk_controls.DEFAULT, start_cash=D('18.027'), start_base=D('582.56798'),
            start_cost_basis=D('13.067607'), start_anchor=D('0.02432'),
        )
        self.assertEqual(res_r11['trade_count'], 0)
        self.assertEqual(res_r12['trade_count'], 1)
        self.assertEqual(res_r12['trades'][0]['reason'], 'TRAILING_PROFIT_LOCK')
        self.assertGreater(res_r12['end_eq'], res_r11['end_eq'] + 1.5)
        self.assertLess(res_r12['max_drawdown_pct'], res_r11['max_drawdown_pct'] / 3.0)

    def test_twr_ignores_capital_deposit_jumps_across_epochs(self):
        t0 = 1798200000.0
        # Flat equity 30 -> 30, then +10 USDT deposit at epoch 5 -> 40 -> 40
        pts = [
            (t0 + 0 * 3600, 30.0, 4),
            (t0 + 1 * 3600, 30.0, 4),
            (t0 + 2 * 3600, 40.0, 5),
            (t0 + 3 * 3600, 40.0, 5),
        ]
        m = quant_audit.compute_risk_metrics(pts, initial_capital=40.0)
        self.assertEqual(m['epoch_transitions_skipped'], 1)
        self.assertAlmostEqual(m['twr_return_pct'], 0.0, places=4)
        self.assertIsNone(m['realized_vol_annual_pct'])


if __name__ == '__main__':
    unittest.main()
