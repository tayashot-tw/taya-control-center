import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import safe_storage
import trade_runner


class StorageTests(unittest.TestCase):
    def test_windows_read_lock_is_retried_without_losing_snapshot(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/'runtime.json'
            replace = safe_storage.os.replace
            calls = []
            def blocked_twice(source, target):
                calls.append(str(source))
                if len(calls) <= 2:
                    raise PermissionError('Windows reader holding target')
                replace(source, target)
            with patch.object(safe_storage.os, 'replace', side_effect=blocked_twice), patch.object(safe_storage.time, 'sleep'):
                safe_storage.atomic_json(path, {'phase':'thinking'})
            self.assertEqual(json.loads(path.read_text())['phase'], 'thinking')
            self.assertEqual(len(calls), 3)
            self.assertEqual(list(Path(tmp).glob('*.partial')), [])

    def test_permanent_failure_preserves_ledger_and_does_not_get_suppressed(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/'state.json'
            safe_storage.atomic_json(path, {'pending':'saved-intent'})
            ledger = trade_runner.Ledger.__new__(trade_runner.Ledger)
            ledger.path, ledger.state = path, {'pending':None}
            with patch.object(safe_storage.os, 'replace', side_effect=PermissionError()), patch.object(safe_storage.time,'sleep'):
                with self.assertRaises(PermissionError):
                    ledger.save()
            self.assertEqual(json.loads(path.read_text()), {'pending':'saved-intent'})
            self.assertEqual(list(Path(tmp).glob('*.partial')), [])

    def test_monitoring_failure_does_not_abort_runner(self):
        with patch.object(trade_runner, 'atomic_json', side_effect=PermissionError()), patch.object(trade_runner.sys, 'stderr'):
            self.assertFalse(trade_runner.heartbeat(Path('unused'),'thinking'))

    def test_invalid_value_never_replaces_good_snapshot(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/'runtime.json'
            safe_storage.atomic_json(path, {'ok':True})
            with self.assertRaises(ValueError):
                safe_storage.atomic_json(path, {'bad':float('nan')})
            self.assertEqual(json.loads(path.read_text()), {'ok':True})
