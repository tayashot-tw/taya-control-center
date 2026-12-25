"""Exercise the worker recovery path without credentials or exchange access."""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch, Mock, call

import portfolio
import trade_runner as runner
from bigone_client import BigONE, MarketDataUnavailable, PAIR, PAIRS, D


GOOD = {'bid': {'price':'3'}, 'ask': {'price':'4'}}


class QuoteRecovery(unittest.TestCase):
    def test_empty_or_malformed_quotes(self):
        api = BigONE()
        for result in (None, {}, dict(GOOD, bid=None), dict(GOOD, ask=None),
                       dict(GOOD, bid={'price': 'NaN'}), dict(GOOD, ask={'price': '1'}),
                       dict(GOOD, ask={'price': None}), dict(GOOD, bid={'price':'0'})):
            with self.subTest(result=result), patch.object(api,'request',return_value=result):
                with self.assertRaises(MarketDataUnavailable):
                    api.ticker()
        with patch.object(api,'request',return_value=GOOD):
            self.assertEqual(api.ticker(),(D(3),D(4)))

    def test_depth_absent_and_wrong_market(self):
        api = BigONE()
        for result in (None, {'bids': [], 'asks': []}, {'bids':[None],'asks':None},
                       {'bids':[{'price':3,'quantity':0}], 'asks':[{'price':4,'quantity':5}]}):
            with patch.object(api,'request',return_value=result):
                with self.assertRaises(MarketDataUnavailable):
                    portfolio.book(api,PAIR)
        with patch.object(api,'request',return_value=dict(GOOD,asset_pair_name='OTHER')):
            with self.assertRaises(ValueError):
                api.ticker()
            with self.assertRaises(ValueError):
                portfolio.book(api,PAIR)

    def test_no_empty_account_or_private_retry(self):
        api = BigONE()
        for result in (None, [], [None]):
            with patch.object(api,'request',return_value=result):
                with self.assertRaises(RuntimeError) as e:
                    api.spot_snapshot()
                self.assertNotIsInstance(e.exception,MarketDataUnavailable)

    def test_http_null_is_recoverable_only_for_public_read(self):
        from io import BytesIO
        api = BigONE('test','test')
        for path, method, private, expected in [
            ('/asset_pairs/PAXG-USDT/ticker','GET',False,MarketDataUnavailable),
            ('/viewer/orders','POST',True,RuntimeError),
            ('/viewer/accounts','GET',True,RuntimeError)]:
            with patch('bigone_client.urlopen',return_value=BytesIO(b'null')) as send:
                with self.assertRaises(expected) as e:
                    api.request(path,method,private=private)
                self.assertIs(type(e.exception),expected)
                send.assert_called_once()

    def run_paper(self, replies, stop=False, decisions=(False,)):
        with tempfile.TemporaryDirectory() as tmp:
            folder=Path(tmp)
            api=BigONE()
            quotes=iter(replies)
            def read(path, **kwargs):
                if path=='/asset_pairs':
                    return [dict(name=p,min_quote_value='1') for p in PAIRS]
                self.assertTrue(path.endswith('/ticker'))
                return next(quotes)
            api.request=Mock(side_effect=read)
            api.exchange_time=Mock(side_effect=[1800000002,1800000002,1800000022,1800000022])
            engine=Mock()
            engine.decide.side_effect=decisions
            waits=[]
            def sleep(delay):
                self.assertIsNone(api.deadline)
                waits.append((delay,json.loads((folder/'runtime.json').read_text('utf8'))['phase']))
                if stop:
                    (folder/'STOP').touch()
            with (patch.object(runner,'PAPER',folder), patch.object(runner,'ROOT',folder),
                  patch.object(runner,'ACTIVE_DIR',None), patch.object(sys,'argv',['paper']),
                  patch.object(runner,'BigONE',return_value=api),
                  patch.object(runner,'MultiEngine',return_value=engine),
                  patch.object(runner.time,'sleep',side_effect=sleep),
                  patch.object(api,'create',side_effect=AssertionError('no orders')) as order,
                  patch.object(runner,'paper_open',side_effect=AssertionError('no paper orders')),
                  patch('builtins.print')):
                runner.main()
                order.assert_not_called()
            return waits,engine.decide.call_count

    def test_startup_and_running_recover_without_order(self):
        waits,decisions=self.run_paper([None,GOOD,dict(GOOD,bid=None),GOOD])
        self.assertEqual(waits,[(5,'network_wait')]*2)
        self.assertEqual(decisions,1)

    def test_stop_while_waiting(self):
        self.assertEqual(self.run_paper([GOOD,None],stop=True),([(5,'network_wait')],0))

    def test_recovery_during_inference_clears_deadline(self):
        self.assertEqual(self.run_paper([GOOD,GOOD,GOOD],decisions=[MarketDataUnavailable('KAS'),False]),
                         ([(5,'network_wait')],2))

    def test_unrelated_failure_stops(self):
        with self.assertRaisesRegex(RuntimeError,'account mismatch'):
            self.run_paper([GOOD,GOOD],decisions=[RuntimeError('account mismatch')])

    def test_timeout_reloads_both_models(self):
        engine=runner.MultiEngine.__new__(runner.MultiEngine)
        engine.ledger=SimpleNamespace(enabled=PAIRS)
        engine.brain={}
        engine.paths={p:p+'.pt' for p in PAIRS}
        with patch('gpu_fly.GPUFly') as model:
            engine.reload()
            self.assertEqual(model.call_args_list,[call(p+'.pt') for p in PAIRS])
            self.assertEqual(set(engine.brain),set(PAIRS))
