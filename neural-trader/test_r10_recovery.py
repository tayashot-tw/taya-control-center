"""Exercise the runner's STOP path without any account or external requests."""
import io
import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.error import URLError

from bigone_client import BigONE, TransientNetworkError
from decision_context import DecisionDeadlineExceeded
import trade_runner as runner


class InterruptibleReads(unittest.TestCase):
    def setUp(self):
        self.root=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.stop=self.root/'STOP'
        self.api=BigONE()
        self.ledger=SimpleNamespace(state={})
        runner.install_recovery(self.api,self.ledger,self.root)

    def test_stop_during_backoff_never_retries(self):
        waits=[]
        def wait(delay):
            waits.append(delay)
            self.stop.touch()
        self.api.retry_wait=wait
        with patch('bigone_client.urlopen',side_effect=URLError(TimeoutError('private'))) as send:
            with self.assertRaises(runner.ReadStopped):
                self.api.request('/asset_pairs/PAXG-USDT/ticker')
        self.assertEqual(waits,[.25])
        send.assert_called_once()
        detail=json.loads((self.root/'runtime.json').read_text(encoding='utf8'))['detail']
        self.assertIn('PAXG-USDT 行情 逾時',detail)
        self.assertNotIn('private',detail)

    def test_stalled_socket_can_be_abandoned_without_second_request(self):
        release=threading.Event()
        done=threading.Event()
        def block(*a,**kw):
            self.stop.touch()
            release.wait(4)
            done.set()
            return io.BytesIO(b'{"code":0,"data":123}')
        try:
            with patch('bigone_client.urlopen',side_effect=block) as send:
                with self.assertRaises(runner.ReadStopped):
                    self.api.request('/ping')
                self.assertFalse(done.is_set())
                send.assert_called_once()
        finally:
            release.set()
            self.assertTrue(done.wait(1))

    def test_stop_before_connect_or_after_response(self):
        self.stop.touch()
        with patch.object(self.api,'_request_once') as read:
            with self.assertRaises(runner.ReadStopped):self.api.request('/ping')
            read.assert_not_called()
        self.stop.unlink()
        with patch.object(self.api,'_request_once',side_effect=lambda *a:self.stop.touch()):
            with self.assertRaises(runner.ReadStopped):self.api.request('/viewer/accounts')

    def test_pending_settlement_stays_available_and_post_never_retried(self):
        self.stop.touch()
        self.ledger.state['pending']={'payload':{'side':'BID'}}
        with patch.object(self.api,'_request_once',return_value='verified') as read:
            for path in ['/viewer/order','/viewer/accounts']:
                self.assertEqual(self.api.request(path),'verified')
            with self.assertRaises(runner.ReadStopped):self.api.request('/asset_pairs')
            self.assertEqual(read.call_count,2)
        with patch.object(self.api,'_request_once',side_effect=TransientNetworkError()) as send:
            with self.assertRaises(TransientNetworkError):self.api.request('/viewer/order/cancel','POST')
            send.assert_called_once()
        self.ledger.state={'conversion_pending':{'payload':{'side':'ASK'}}}
        with patch.object(self.api,'_request_once',return_value='verified'):
            self.assertEqual(self.api.request('/viewer/order'),'verified')

    def test_read_recovers_when_user_did_not_stop(self):
        waits=[]
        self.api.retry_wait=waits.append
        with patch.object(self.api,'_request_once',side_effect=[TransientNetworkError(),'ok']) as calls:
            self.assertEqual(self.api.request('/viewer/accounts'),'ok')
            self.assertEqual(calls.call_count,2)
        self.assertEqual(sum(waits),2)
        self.assertEqual(json.loads((self.root/'runtime.json').read_text(encoding='utf8'))['phase'],'reconnecting')

    def test_late_get_result_not_accepted(self):
        def expire(*args):
            self.api.deadline=time.monotonic()-1
            return 3
        with patch.object(self.api,'_request_once',side_effect=expire):
            with self.assertRaises(DecisionDeadlineExceeded):self.api.request('/asset_pairs')

    def test_pending_reconcile_only_is_not_blocked_by_stop_marker(self):
        self.stop.touch()
        runner.install_recovery(self.api,self.ledger,self.root,reconcile_only=True)
        with patch.object(self.api,'_request_once',return_value=123):
            self.assertEqual(self.api.request('/viewer/order'),123)
