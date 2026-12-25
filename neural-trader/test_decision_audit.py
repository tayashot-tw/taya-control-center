import io
import json
import unittest
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

from decision_audit import audit, timestamp


def event(seconds, side='HOLD', price=2, base=1, cash=10, **overrides):
    time = datetime(2026, 1, 1, tzinfo=timezone.utc) + timedelta(seconds=seconds)
    return {'time': time.isoformat(), 'live': True, 'capital_epoch': 0,
            'base': str(base), 'cash': str(cash), 'equity_usdt': str(cash + base * price),
            'decision': {'side': side, 'gate_spikes': 1, 'left_hz': 10 if side == 'SELL' else 0,
                         'right_hz': 10 if side == 'BUY' else 0, 'decoder': 'v7'},
            **overrides}


def report(*rows, tail=b'', **options):
    data = b''.join(json.dumps(row).encode() + b'\n' for row in rows) + tail
    with patch.object(Path, 'open', return_value=io.BytesIO(data)) as source:
        result = audit(Path('events.jsonl'), **options)
        source.assert_called_once_with('rb')
        return result


class DecisionAuditTests(unittest.TestCase):
    def test_maker_cost_requires_consistent_deltas_and_remaining_size(self):
        initial = event(0, 'BUY', order={'side':'BID','amount':'2','price':'2','post_only':True})
        initial['decision']['maker_fee_rate'] = '.002'
        rows = [initial, event(60, base=1.998, cash=8), event(90, base=2.996, cash=6),
                event(120, base=3.994, cash=4)]
        proxy = report(*rows)['groups'][0]['accounting']['maker_cost_proxy']
        self.assertEqual(proxy['consistent_intervals'], 2)
        self.assertEqual(Decimal(proxy['estimated_fee_usdt']), Decimal('.008'))
        self.assertEqual(proxy['median_seconds_to_observed_change'], 75)
        for other in (event(200, base=1.998, cash=8), event(100, base=2, cash=8)):
            proxy = report(initial, other)['groups'][0]['accounting']['maker_cost_proxy']
            self.assertIsNone(proxy['estimated_fee_usdt'])

    def test_version_and_capital_boundaries_do_not_join_noncontiguous_history(self):
        for change in ({'decoder': 'other'}, {'retina_version': 'r2'},
                       {'recent_execution_context': {'execution_basis': 'net_inventory_deltas'}},
                       {'learning': {'version': 'v2'}}, {'sensory_format': 'new'}, {'model': 'other'}):
            middle = event(150)
            middle['decision'].update(change)
            groups = report(event(0, 'BUY'), middle, event(300))['groups']
            self.assertEqual([g['rows'] for g in groups], [1, 1, 1])
            self.assertFalse(any(g['signals']['labeled_rows_including_hold'] for g in groups))
        for change in ({'capital_epoch': 1}, {'live': False}):
            groups = report(event(0, 'BUY'), event(150), event(300, cash=100, **change))['groups']
            self.assertEqual([g['accounting']['marked_return_pct'] for g in groups], [0, 0])

    def test_no_label_across_gap_and_trace_resets(self):
        rows = [event(0, 'SELL'), event(119, 'SELL'), event(300, 'BUY'), event(480), event(600, price=3)]
        sig = report(*rows)['groups'][0]['signals']
        self.assertEqual(sig['gaps'], 1)
        self.assertEqual(sig['labeled_rows_including_hold'], 1)
        self.assertEqual(sig['all']['two_timescale']['correct'], 1)

    def test_label_uses_first_observation_at_least_300_and_at_most_390_seconds(self):
        for end, valid in [(300, 1), (390, 1), (391, 0)]:
            sig = report(event(0, 'BUY'), event(150), event(299, price=1),
                         event(end, price=3), event(end+1, price=1))['groups'][0]['signals']
            self.assertEqual(sig['all']['baseline']['correct'], valid)
            self.assertEqual(sig['all']['baseline']['wrong'], 0)

    def test_filtered_nonoverlap_uses_baseline_anchors_not_later_winners(self):
        first = event(0, 'BUY')
        first['decision']['gate_spikes'] = 0
        sig = report(first, event(30, 'BUY'), event(180), event(300, price=1),
                     event(330, price=3))['groups'][0]['signals']
        self.assertEqual(sig['all']['baseline']['signals'], 2)
        self.assertEqual(sig['all']['two_timescale']['correct'], 1)
        self.assertEqual(sig['nonoverlap']['baseline']['wrong'], 1)
        self.assertEqual(sig['nonoverlap']['two_timescale']['signals'], 0)

    def test_slow_trace_can_veto_even_when_fast_has_reversed(self):
        reversal = event(30, 'BUY')
        reversal['decision']['right_hz'] = 1 / .3
        sig = report(event(0, 'SELL'), reversal, event(150, 'BUY'), event(330, price=3))['groups'][0]['signals']
        self.assertEqual(sig['all']['baseline']['correct'], 1)
        self.assertEqual(sig['all']['two_timescale']['correct'], 0)
        self.assertEqual(sig['all']['two_timescale']['wrong'], 1)

    def test_flats_are_separate_and_holds_create_no_signal(self):
        rows = [event(0, 'SELL'), event(150), event(300), event(450)]
        rows[1]['decision']['right_hz'] = 50
        sig = report(*rows)['groups'][0]['signals']
        self.assertEqual(sig['labeled_rows_including_hold'], 2)
        for metric in sig['all'].values():
            self.assertEqual((metric['signals'], metric['flat']), (1, 1))
            self.assertIsNone(metric['accuracy_ex_flat_pct'])

    def test_ledger_identity_and_passive_initial_mix(self):
        rows = [event(0, 'BUY', base=2, order={'side': 'BID'}),
                event(30, base=3, cash=7, price=4), event(60, base=2, cash=12, price=6)]
        account = report(*rows)['groups'][0]['accounting']
        self.assertEqual(account['net_buy_intervals'], 1)
        self.assertEqual(account['net_sell_intervals'], 1)
        self.assertEqual(account['opposed_changes_on_hold_rows'], 2)
        self.assertEqual(account['submitted_events'], 1)
        self.assertEqual(Decimal(account['net_cash_turnover_proxy_usdt']), 8)
        self.assertEqual(Decimal(account['balance_effect_usdt']), 0)
        self.assertEqual(Decimal(account['market_effect_usdt']), 10)
        self.assertEqual(Decimal(account['marked_change_usdt']), 10)
        self.assertEqual(Decimal(account['versus_hold_usdt']), 2)

    def test_explicit_mark_allows_empty_inventory_without_inventing_a_price(self):
        rows = [event(0, 'SELL'), event(150), event(300, base=0, cash=11)]
        missing = report(*rows)['groups'][0]
        self.assertEqual(missing['signals']['labeled_rows_including_hold'], 0)
        self.assertIsNone(missing['accounting']['balance_effect_usdt'])
        self.assertIsNone(missing['accounting']['versus_hold_usdt'])
        rows[-1]['mark_bid'] = '1'
        known = report(*rows)['groups'][0]
        self.assertEqual(known['signals']['all']['two_timescale']['correct'], 1)
        self.assertEqual(Decimal(known['accounting']['versus_hold_usdt']), 0)

    def test_rejects_bad_data_and_ignores_only_incomplete_tail(self):
        self.assertTrue(report(event(0), tail=b'{"time":')['ignored_partial_tail'])
        with self.assertRaises(ValueError):
            report(event(0), tail=b'{bad}\n')
        for bad in [event(0), event(-1), event(30, mark_bid='NaN'), event(30, mark_bid=3),
                    event(30, time='2026-01-01T00:00:30'), event(30, 'invalid')]:
            with self.assertRaises(ValueError):
                report(event(0), bad)

    def test_inclusive_cutoff_and_latest(self):
        rows = [event(0), event(30, capital_epoch=1), event(60, capital_epoch=1)]
        groups = report(*rows, until=timestamp('2026-01-01T08:00:30+08:00'), latest=True)['groups']
        self.assertEqual(len(groups), 1)
        self.assertEqual(groups[0]['rows'], 1)
        self.assertEqual(groups[0]['version']['capital_epoch'], 1)


if __name__ == '__main__':
    unittest.main()
