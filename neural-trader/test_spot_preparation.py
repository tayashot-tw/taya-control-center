"""Standalone first-run cash preparation tests with fake accounts only."""
import json,hashlib,tempfile
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch,Mock
from bigone_client import D,TransientNetworkError
import spot_preparation as sp
import capital


def sample(pearl='2',cash='8'):
    return {k:{'free':D(q),'total':D(q)} for k,q in
        [('PEARL',pearl),('USDT',cash),('BTC','.05'),('KAS','0'),('PAXG','0')]}


class PreparationTests(TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.d=Path(temp.name)/'bigone-dual-live'
        self.fingerprint=hashlib.sha256(b'fake').hexdigest()
        self.api=Mock()
        patcher=patch.object(sp,'BigONE',return_value=self.api)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.rule=dict(name='PEARL-USDT',base_asset=dict(symbol='PEARL'),quote_asset=dict(symbol='USDT'),
                       base_scale=4,quote_scale=4,min_quote_value='2',max_quote_value='10000')
        self.api.rules.return_value=self.rule
        self.api.ticker.return_value=(D('1.5'),D('1.51'))
        self.api.trading_fees.return_value={'taker_fee_rate':'0.002'}
        self.api.request.return_value=[self.rule]
        self.api.spot_snapshot.return_value=sample()

    def prepare(self,**kwargs):
        return sp.handle(self.d,'fake','secret',kwargs)

    def test_preview_only_and_no_reuse(self):
        result=self.prepare()
        self.assertEqual(len(result['candidates']),1)
        self.assertNotIn('BTC',str(result))
        self.assertEqual(self.api.request.call_count,1)
        token=result['candidates'][0]['token']
        with self.assertRaises(ValueError):self.prepare(quote=token,confirm_sell=False,allocate=True)
        with self.assertRaises(ValueError):self.prepare(quote=token,confirm_sell=True,allocate=True)
        self.assertEqual(self.api.request.call_count,1)
        for symbol in ['USDT','BTC']:
            with self.assertRaises(ValueError):
                sp.checked_amount(symbol,self.rule,D(1),D(100))

    def test_price_changes_and_tiny_balances(self):
        token=self.prepare()['candidates'][0]['token']
        self.api.ticker.return_value=D(1),D(2)
        with self.assertRaises(ValueError):self.prepare(quote=token,confirm_sell=True,allocate=True)
        self.api.spot_snapshot.return_value=sample('.01')
        self.assertFalse(self.prepare()['candidates'])
        self.assertTrue(all(q.args[0]=='/asset_pairs' for q in self.api.request.call_args_list))

    def test_net_proceeds_allocated_once_on_first_handoff(self):
        token=self.prepare()['candidates'][0]['token']
        old=self.d.parent/'bigone-btc-live'/'state.json'
        old.write_text(json.dumps(dict(live=True,cash='8',key_fingerprint=self.fingerprint,
                           expected_account={'USDT':'8','PEARL':'2'})))
        self.api.spot_snapshot.side_effect=[sample(),sample('1','9.497')]
        def lookup(cid):
            payload=self.api.request.call_args.args[2]
            self.assertEqual(payload['client_order_id'],cid)
            self.assertEqual(payload['side'],'ASK')
            self.assertTrue(payload['immediate_or_cancel'])
            self.assertTrue(sp.load(self.d,self.fingerprint)['pending'])
            return dict(**payload,id='abc',state='CANCELLED',filled_amount='1',avg_deal_price='1.5')
        self.api.lookup.side_effect=lookup
        self.prepare(quote=token,confirm_sell=True,allocate=True)
        for _ in range(2):
            r=capital.initial_request(self.d,self.fingerprint,sample('1','9.497'),None)
            self.assertEqual(D(r['USDT']),D('9.497'))
        self.assertEqual(len(sp.load(self.d,self.fingerprint)['receipts']),1)

    def test_timeout_blocks_start_and_only_reads_original(self):
        token=self.prepare()['candidates'][0]['token']
        self.api.request.side_effect=TransientNetworkError('timeout')
        self.api.lookup.side_effect=TransientNetworkError('waiting')
        with self.assertRaises(TransientNetworkError):self.prepare(quote=token,confirm_sell=True,allocate=False)
        with self.assertRaises(ValueError):capital.initial_request(self.d,self.fingerprint,sample(),None)
        with self.assertRaises(TransientNetworkError):self.prepare()
        self.assertEqual(self.api.request.call_count,2)
        self.assertEqual(self.api.lookup.call_count,2)
