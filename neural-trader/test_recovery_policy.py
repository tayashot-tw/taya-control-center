import io
import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch
from urllib.error import URLError
import ssl

from bigone_client import BigONE,TransientNetworkError,D,plan
from trade_runner import decision_due,execute,Ledger
from test_live import MockExchange,account,RULES
import stop_policy


class RecoveryTests(unittest.TestCase):
    def test_reads_recover_but_creates_are_never_replayed(self):
        client=BigONE('fake','fake');client.retry_reads=True
        waits=[];client.retry_wait=waits.append
        with patch.object(client,'_request_once',side_effect=[TransientNetworkError(),{'restored':True}]) as request:
            self.assertEqual(client.request('/ticker'),{'restored':True})
            self.assertEqual(request.call_count,2)
        with patch.object(client,'_request_once',side_effect=TransientNetworkError()) as request:
            with self.assertRaises(TransientNetworkError):client.create({'asset_pair_name':'PAXG-USDT','side':'ASK','type':'LIMIT','fake':'not-a-real-order'})
            self.assertEqual(request.call_count,1)
        self.assertEqual(waits,[2])

    def test_auth_and_tls_failures_do_not_enter_retry_loop(self):
        client=BigONE('fake','fake');client.retry_reads=True
        with patch.object(client,'_request_once',side_effect=RuntimeError('401')) as request:
            with self.assertRaises(RuntimeError):client.request('/private')
            self.assertEqual(request.call_count,1)
        with patch('bigone_client.urlopen',side_effect=URLError(ssl.SSLCertVerificationError('invalid certificate'))):
            with self.assertRaisesRegex(RuntimeError,'TLS'):client.request('/ticker')

    def test_accepted_order_with_lost_response_is_reconciled_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            ledger=Ledger(Path(tmp),True);ledger.initialize(D('1.6'),account(),'fake',{'id':'fixture','PAXG':'13'})
            client=MockExchange(ledger);client.retry_reads=True
            original=client.create
            def lost_response(payload):
                original(payload)
                raise TransientNetworkError('Lost response after acceptance')
            client.create=lost_response
            execute(client,ledger,plan('SELL',*ledger.inventory(),D('1.6'),D('1.61'),RULES))
            self.assertEqual(len(client.sent),1)
            self.assertIsNone(ledger.state['pending'])

    def test_decisions_repeat_on_same_closed_candle_at_30_seconds(self):
        state={'last_candle':'same-minute','last_decision_started_at':1000}
        self.assertFalse(decision_due(state,1019.99))
        self.assertTrue(decision_due(state,1020))
        self.assertFalse(decision_due(state,999))


class PolicyTests(unittest.TestCase):
    def reason(self,settings,equity,peak=100,minutes=0):
        return stop_policy.reason(stop_policy.validate(settings),D(str(equity)),D('100'),D(str(peak)),minutes)
    def test_user_targets_override_defaults_and_allow_disable(self):
        self.assertEqual(self.reason({'profit_target_usdt':'5'},105),'profit_target_usdt')
        self.assertIsNone(self.reason({'profit_target_usdt':'0'},10000,10000))
        self.assertEqual(self.reason({'max_loss_usdt':'2'},98),'max_loss_usdt')
        self.assertEqual(self.reason({'max_drawdown_pct':'10'},108,120),'max_drawdown_pct')
        self.assertEqual(self.reason({'max_runtime_minutes':'60'},100,100,60),'max_runtime_minutes')
    def test_invalid_policies_fail_closed(self):
        for value in ('NaN','Infinity','-1'):
            with self.assertRaises(ValueError):stop_policy.validate({'max_loss_usdt':value})
        with self.assertRaises(ValueError):stop_policy.validate({'max_drawdown_pct':101})
        with self.assertRaises(ValueError):stop_policy.validate({'loss_action':'ignore'})
