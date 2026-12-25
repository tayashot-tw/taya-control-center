import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import dashboard


class DashboardChecks(unittest.TestCase):
    def test_only_budget_data_is_exposed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            directory=root/'runs/bigone-dual-live'
            directory.mkdir(parents=True)
            state={'live':True,'base':'13','cash':'0','initial_equity':'20.8',
                   'key_fingerprint':'DO-NOT-EXPOSE','expected_account':{'private':'DO-NOT-EXPOSE'},
                   'pending':{'payload':{'client_order_id':'DO-NOT-EXPOSE'}}}
            (directory/'state.json').write_text(json.dumps(state),encoding='utf-8')
            with patch.object(dashboard,'ROOT',root),patch.dict(dashboard.CACHE,
                    {'ticker':{'bid':'1.6','ask':'1.61'},'candles':[],'time':0,'error':None}):
                result=dashboard.snapshot('live')
            self.assertNotIn('DO-NOT-EXPOSE',json.dumps(result))
            self.assertTrue(result['state']['pending'])
            self.assertEqual(result['state']['estimated_pnl'],'0.0')

    def test_missing_live_state_is_not_simulated_state(self):
        with tempfile.TemporaryDirectory() as tmp,patch.object(dashboard,'ROOT',Path(tmp)):
            self.assertIsNone(dashboard.snapshot('live')['state'])

    def test_truncated_log_is_ignored(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'events.jsonl'
            path.write_text('broken\n{"time":"2026-12-12T00:00:00Z","cash":"2"}\n{"partial":',encoding='utf-8')
            self.assertEqual(len(dashboard.events(path)),1)


if __name__=='__main__':
    unittest.main()
