"""Regression tests for R14 KAS-USDT single-pair mode (PAXG disabled)."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import broadcast_view
import dashboard
import portfolio as pf
import trade_runner as tr
from bigone_client import ACTIVE_PAIRS, D, PAIR


KAS = 'KAS-USDT'


class KasOnlyTests(unittest.TestCase):
    def test_active_pairs_is_kas_only(self):
        self.assertEqual(ACTIVE_PAIRS, (KAS,))

    def test_check_universe_allows_kas_only_when_paxg_zero_and_fails_closed_if_paxg_held(self):
        flat = {'pair': PAIR, 'base': '0', 'cash': '18', 'positions': {'KAS': '500'}}
        pf.check_universe(flat, ACTIVE_PAIRS)

        held_paxg = {'pair': PAIR, 'base': '0.001', 'cash': '18', 'positions': {'KAS': '500'}}
        with self.assertRaisesRegex(ValueError, '帳本持有停用市場資產'):
            pf.check_universe(held_paxg, ACTIVE_PAIRS)

    def test_multi_engine_only_loads_kas_brain_and_never_touches_paxg(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            ledger = tr.Ledger(folder, False)
            ledger.enabled = ACTIVE_PAIRS
            ledger.initialize(D('0.024'))
            client = Mock()
            client.exchange_time.return_value = 1800000000.0
            with patch('gpu_fly.GPUFly') as gpu_cls, patch('trade_runner.ExternalMarkets') as ext_cls:
                engine = tr.MultiEngine(client, ledger, folder)
            self.assertEqual(list(engine.brain.keys()), [KAS])
            self.assertNotIn(PAIR, engine.brain)
            gpu_cls.assert_called_once_with(folder / 'brain-KAS.pt')
            ext_cls.assert_called_once_with(clock=client.exchange_time, pair=KAS)

    def test_marks_and_stop_reason_use_kas_without_fetching_paxg(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            ledger = tr.Ledger(folder, False)
            ledger.enabled = ACTIVE_PAIRS
            ledger.initialize(D('0.024'))
            ledger.state.update(base='0', cash='10', positions={'KAS': '500'},
                                initial_equity='22', capital_basis_usdt='22')
            ledger.minimums = {KAS: D('2')}
            client = Mock()
            client.ticker.return_value = (D('0.024'), D('0.02405'))
            bid, ask = ledger.marks(client)
            self.assertEqual((bid, ask), (D('0.024'), D('0.02405')))
            client.ticker.assert_called_once_with(KAS)
            self.assertEqual(ledger.bids.get(KAS), D('0.024'))
            self.assertNotIn(PAIR, ledger.bids)
            self.assertIsNone(ledger.stop_reason(bid, D('2'), pair=KAS))

    def test_dashboard_and_broadcast_project_only_kas_when_paxg_flat(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            live_dir = root / 'runs' / 'bigone-dual-live'
            live_dir.mkdir(parents=True)
            state = {
                'pair': PAIR,
                'live': True,
                'base': '0',
                'cash': '18.03',
                'positions': {'KAS': '582.57'},
                'initial_equity': '30.0',
                'capital_basis_usdt': '30.0',
                'focus': KAS,
                'comparison_time': 1800000000.0,
                'decision_interval_seconds': 20,
                'comparison': {
                    PAIR: {'side': 'HOLD', 'reason': 'stale'},
                    KAS: {'side': 'HOLD', 'reason': '觀望'},
                },
            }
            (live_dir / 'state.json').write_text(json.dumps(state), encoding='utf-8')
            (live_dir / 'runtime.json').write_text(
                json.dumps({'phase': 'waiting', 'detail': '等待下輪決策', 'time': 1800000000.0}),
                encoding='utf-8',
            )
            kas_cache = {'time': 1800000000.0, 'ticker': {'pair': KAS, 'bid': '0.0241', 'ask': '0.0242'}, 'candles': [], 'error': None}
            with patch.object(dashboard, 'ROOT', root), patch.dict(dashboard.KAS_CACHE, kas_cache):
                snap = dashboard.snapshot('live')
            self.assertEqual(snap['pair'], KAS)
            self.assertEqual(snap['dual']['active_pairs'], [KAS])
            self.assertEqual(list(snap['dual']['quotes'].keys()), [KAS])
            self.assertEqual(list(snap['dual']['rows'].keys()), [KAS])
            self.assertTrue(snap['runtime']['detail'].startswith('KAS · '))

            proj = broadcast_view.project(snap)
            self.assertEqual(proj['portfolio']['assets'], ['KAS'])
            self.assertEqual(list(proj['portfolio']['markets'].keys()), ['KAS'])
            self.assertNotIn('PAXG', proj['portfolio']['markets'])


if __name__ == '__main__':
    unittest.main()
