"""Synthetic exchange responses only. No authenticated connections."""
import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock,patch

from bigone_client import D,TransientNetworkError
from dashboard import pending_summary
from test_live import account
from trade_runner import Ledger,reconcile


class ConfirmationTests(unittest.TestCase):
    def setUp(self):
        directory=tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.ledger=Ledger(Path(directory.name),True)
        self.ledger.initialize(D('1.6'),account(),'test-key',{'id':'fixture','PAXG':'13'})
        self.payload=dict(asset_pair_name='PAXG-USDT',side='ASK',type='LIMIT',
                          client_order_id='private-cid',price='1.5825',amount='3.3291')
        self.intent={'payload':self.payload,'before':{'PAXG':'13','USDT':'0'},'created':1}
        self.ledger.state['pending']=self.intent
        self.ledger.save()
        self.before=copy.deepcopy(self.ledger.state)
        self.response={**self.payload,'id':'private-id','state':'PENDING',
                       'price':'1.58250000','amount':'3.32910000','filled_amount':'0'}
        self.client=Mock(retry_reads=True)
        self.client.balances.return_value=account()

    def unchanged(self):
        self.assertEqual(self.before,self.ledger.state)
        self.assertEqual(self.before,json.loads(self.ledger.path.read_text(encoding='utf8')))
        self.client.create.assert_not_called()

    def test_payout_during_open_order_excluded_once_even_after_fill(self):
        self.client.lookup.return_value=self.response
        self.client.balances.return_value={**account(),'PEARL':{'total':D('5.2001'),'free':D('5.2001')}}
        for _ in range(2):
            reconcile(self.client,self.ledger,cancel_open=False)
            self.assertEqual(self.ledger.inventory(),(D(13),D(0)))
            self.ledger=Ledger(self.ledger.path.parent,True)
        self.client.lookup.return_value={**self.response,'filled_amount':'1'}
        self.client.balances.return_value={**account('12','1.58'),'PEARL':{'total':D('5.2001'),'free':D('5.2001')}}
        reconcile(self.client,self.ledger,cancel_open=False)
        self.assertEqual(self.ledger.inventory(),(D(12),D('1.58')))
        self.client.lookup.return_value={**self.response,'filled_amount':'1','state':'CANCELLED'}
        self.client.balances.return_value={**account('12','1.58'),'PEARL':{'total':D('5.7'),'free':D('5.7')}}
        reconcile(self.client,self.ledger,cancel_open=False)
        self.assertEqual(self.ledger.inventory(),(D(12),D('1.58')))
        self.assertIsNone(self.ledger.state['pending'])
        self.client.cancel.assert_not_called()

    def test_no_cancel_for_mismatch_or_missing_field(self):
        for key,value in [('asset_pair_name','OTHER-USDT'),('id',''),('client_order_id','other'),
                          ('amount','3.3292'),('side','BID'),('price','1.5824'),('state','UNKNOWN'),
                          ('filled_amount','-1'),('filled_amount','4'),('filled_amount','NaN'),
                          ('price','Infinity'),('price','broken'),('state','FILLED'),('type','MARKET')]:
            for missing in [False,True] if key!='type' else [False]:
                with self.subTest(key=key,missing=missing,value=value):
                    response={**self.response,key:value}
                    if missing: del response[key]
                    self.client.lookup.return_value=response
                    with self.assertRaises(RuntimeError): reconcile(self.client,self.ledger)
                    self.client.cancel.assert_not_called()
                    self.client.balances.assert_not_called()
                    self.unchanged()

    def test_fill_during_balance_read_is_not_classified_as_deposit(self):
        self.payload['side']='BID'
        self.intent['before']={'PAXG':'13','USDT':'5'}
        self.ledger.state['cash']='5'
        open_order={**self.response,'side':'BID'}
        self.client.lookup.side_effect=[open_order,{**open_order,'filled_amount':'1'}]
        self.client.balances.side_effect=[account('14','5'),account('14','3.42')]

        reconcile(self.client,self.ledger,cancel_open=False)

        self.assertEqual(self.ledger.inventory(),(D('14'),D('3.42')))
        self.assertNotIn('unallocated_pearl',self.ledger.state['pending'])
        self.assertNotIn('last_unallocated_pearl',self.ledger.state)
        self.client.cancel.assert_not_called()

    def test_cancel_retry_and_racing_fill_recheck_full_identity(self):
        for error in [TransientNetworkError(),RuntimeError(),None]:
            with self.subTest(error=error):
                self.client.reset_mock()
                self.client.cancel.side_effect=error
                self.client.lookup.side_effect=[self.response,{**self.response,'price':'1.6000'}]
                with self.assertRaises(RuntimeError): reconcile(self.client,self.ledger)
                self.client.cancel.assert_called_once_with('private-cid')
                self.client.balances.assert_not_called()
                self.unchanged()

    @patch('trade_runner.time.sleep',return_value=None)
    def test_reconnect_never_replays_cancel_if_closed(self,_):
        self.client.cancel.side_effect=TransientNetworkError()
        self.client.lookup.side_effect=[self.response,{**self.response,'state':'CANCELLED'}]
        reconcile(self.client,self.ledger)
        self.client.cancel.assert_called_once()
        self.assertIsNone(self.ledger.state['pending'])

    @patch('trade_runner.time.sleep',return_value=None)
    def test_balance_retry_rejects_regression_or_different_exchange_id(self,_):
        for changes in [{'filled_amount':'0'},{'id':'other'},{'amount':'3.33'}]:
            response={**self.response,'filled_amount':'1'}
            self.client.lookup.side_effect=[response,{**response,**changes}]
            with self.assertRaises(RuntimeError): reconcile(self.client,self.ledger,cancel_open=False)
            self.unchanged()

    def test_pending_summary_is_private_and_uses_only_current_intent(self):
        before=pending_summary(self.intent)
        self.assertFalse(before['identity_verified'])
        self.assertNotIn('remaining_quote_usdt',before)
        self.assertEqual(before['original_quote_usdt'],'5.26830075')
        self.client.lookup.return_value={**self.response,'filled_amount':'1.0000'}
        self.client.balances.return_value=account('12','1.58')
        reconcile(self.client,self.ledger,cancel_open=False)
        current=pending_summary(self.intent)
        self.assertTrue(current['identity_verified'])
        self.assertGreater(current['last_checked'],1)
        self.assertEqual(current['remaining_quote_usdt'],'3.68580075')
        self.assertEqual(current['filled_amount'],'1.0000')
        self.assertNotIn('private',json.dumps(current))
        self.assertFalse(pending_summary({**self.intent,'remaining_amount':'2'})['identity_verified'])
        self.client.lookup.return_value={**self.response,'id':'other','filled_amount':'1.0000'}
        with self.assertRaises(RuntimeError): reconcile(self.client,self.ledger)
        self.client.cancel.assert_not_called()
