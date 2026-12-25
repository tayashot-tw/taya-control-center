import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch
import numpy as np
from bigone_client import D,BigONE,affordable_order,fee_reserve,TransientNetworkError
from trade_runner import Ledger,execute
from decision_context import remaining,DecisionDeadlineExceeded,recent_execution,history_image
from reward_signal import reward_signal
from test_live import account,RULES,MockExchange
import capital


class CapitalChecks(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.path=Path(self.tmp.name)
        self.ledger=Ledger(self.path,True);self.ledger.initialize(D('1.6'),account(),'fake',{'id':'fixture','PAXG':'13'})
    def tearDown(self):self.tmp.cleanup()

    def test_direct_mining_credit_does_not_expand_allocation(self):
        from trade_runner import check_account
        s=self.ledger.state
        s.update(base='1.81243680',cash='11.69708233308',
                 expected_account={'PAXG':'2.61292884','USDT':'11.69708233308'})
        request={'id':'manual','PAXG':'5.199','USDT':'0'}
        actual=account('7.81192884',s['cash'])
        new=capital.apply(s,request,actual,D('1.5'))
        self.ledger.state=new
        self.assertEqual(D(new['base']),D('7.01143680'))
        self.assertEqual(D(new['capital_basis_usdt'])-D(s['capital_basis_usdt']),D('7.7985'))
        check_account(new,{**actual,'PEARL':{'free':D('8.123'),'total':D('8.123')}},self.ledger)
        reopened=Ledger(self.path,True).state
        self.assertEqual(reopened['expected_account']['PEARL'],'8.123')
        self.assertEqual(reopened['base'],new['base'])
        self.assertEqual(reopened['cash'],s['cash'])
        self.assertTrue(capital.applied(reopened,request))
        for a in (account('8.122',s['cash']),account('8.123','12')):
            with self.assertRaises(RuntimeError):check_account(new,a,self.ledger)

    def test_deposit_is_not_profit_or_reward_and_is_idempotent(self):
        state=self.ledger.state;state['reward_reference_equity']='20.7584';state['peak_equity']='20.8'
        request={'id':'deposit-1','PAXG':'0','USDT':'10'}
        changed=capital.apply(state,request,account('13','10'),D('1.6'),D('.002'))
        self.assertEqual(D(changed['initial_equity']),D('20.8'))
        self.assertEqual(D(changed['capital_basis_usdt']),D('30.8'))
        self.assertEqual(reward_signal('30.7584',changed['reward_reference_equity'])['value'],0)
        again=capital.apply(changed,request,account('13','10'),D('1.6'),D('.002'))
        self.assertEqual(again,changed);self.assertEqual(state['cash'],'0')

    def test_allocating_existing_reserve_is_explicit(self):
        self.ledger.state['expected_account']={'PAXG':'15','USDT':'0'}
        result=capital.apply(self.ledger.state,{'id':'r','PAXG':'2','USDT':'0'},account('15'),D('1.6'))
        self.assertEqual(D(result['base']),D(15))

    def test_wrong_deposit_withdrawal_and_overallocation_are_rejected(self):
        for request,observed in [({'id':'a','PAXG':'0','USDT':'5'},account('13','10')),
                                 ({'id':'b','PAXG':'1','USDT':'0'},account('12')),
                                 ({'id':'c','PAXG':'1','USDT':'0'},account('13'))]:
            with self.assertRaises(ValueError):capital.apply(self.ledger.state,request,observed,D('1.6'))

    def test_pending_and_locked_funds_cannot_be_added(self):
        request={'id':'a','PAXG':'0','USDT':'10'}
        self.ledger.state['pending']={'payload':{}}
        with self.assertRaises(ValueError):capital.apply(self.ledger.state,request,account('13','10'),D('1.6'))
        self.ledger.state['pending']=None
        observed=account('13','10');observed['USDT']['free']=D(9)
        with self.assertRaises(ValueError):capital.apply(self.ledger.state,request,observed,D('1.6'))

    def test_initial_allocation_may_contain_either_or_both_assets(self):
        for pearl,cash in [('0','10'),('2','0'),('2','10')]:
            ledger=Ledger(self.path/('new'+pearl+cash),True)
            ledger.initialize(D('1.6'),account(pearl,cash),'fake',{'id':'initial','PAXG':pearl,'USDT':cash})
            self.assertEqual(ledger.inventory(),(D(pearl),D(cash)))

    def test_invalid_and_duplicate_pending_requests(self):
        for value in ({'USDT':'NaN'},{'PAXG':'-1'},{'USDT':'0'}):
            with self.assertRaises(ValueError):capital.amounts(value)
        capital.submit(self.path,{'USDT':'5'},self.ledger.state)
        with self.assertRaises(ValueError):capital.submit(self.path,{'USDT':'5'},self.ledger.state)


class DecisionSafetyChecks(unittest.TestCase):
    def test_both_sides_respect_free_balance_and_fee_reserve(self):
        for side in ('BID','ASK'):
            observed=account('13','10');observed['PAXG']['free']=D(3);observed['USDT']['free']=D(4)
            payload={'side':side,'price':'1.6','amount':'100','asset_pair_name':'PAXG-USDT'}
            result=affordable_order(payload,D(13),D(10),observed,RULES)
            amount=D(result['amount'])
            self.assertLessEqual(amount*fee_reserve(RULES)*(D('1.6') if side=='BID' else D(1)),D(4) if side=='BID' else D(3))
            self.assertEqual(payload['amount'],'100')

    def test_unaffordable_minimum_skips_without_network_mutation(self):
        with tempfile.TemporaryDirectory() as tmp:
            ledger=Ledger(Path(tmp),True);ledger.initialize(D('1.6'),account(),'fake',{'id':'fixture','PAXG':'13'})
            client=MockExchange(ledger);client.account['PAXG']['free']=D('.1')
            self.assertFalse(execute(client,ledger,{'asset_pair_name':'PAXG-USDT','side':'ASK','amount':'12','price':'1.6'},rules=RULES))
            self.assertEqual(client.sent,[]);self.assertIsNone(ledger.state['pending'])

    def test_deadline_expiration_never_sends_or_leaves_unsent_intent(self):
        with tempfile.TemporaryDirectory() as tmp:
            ledger=Ledger(Path(tmp),True);ledger.initialize(D('1.6'),account(),'fake',{'id':'fixture','PAXG':'13'});client=MockExchange(ledger)
            with self.assertRaises(DecisionDeadlineExceeded):
                execute(client,ledger,{'asset_pair_name':'PAXG-USDT','side':'ASK','amount':'2','price':'1.6'},rules=RULES,decision_deadline=time.monotonic()-1)
            self.assertEqual(client.sent,[]);self.assertIsNone(ledger.state['pending'])

    def test_expiry_during_intent_save_is_rolled_back_before_create(self):
        with tempfile.TemporaryDirectory() as tmp:
            ledger=Ledger(Path(tmp),True);ledger.initialize(D('1.6'),account(),'fake',{'id':'fixture','PAXG':'13'});client=MockExchange(ledger)
            with patch('trade_runner.remaining',side_effect=[1,DecisionDeadlineExceeded()]):
                with self.assertRaises(DecisionDeadlineExceeded):
                    execute(client,ledger,{'asset_pair_name':'PAXG-USDT','side':'ASK','amount':'2','price':'1.6'},rules=RULES,decision_deadline=1)
            self.assertEqual(client.sent,[]);self.assertIsNone(ledger.state['pending'])

    def test_read_retry_cannot_outlive_decision_budget(self):
        client=BigONE();client.retry_reads=True;client.deadline=1
        with patch('bigone_client.remaining',side_effect=DecisionDeadlineExceeded()),patch.object(client,'_request_once') as read:
            with self.assertRaises(DecisionDeadlineExceeded):client.request('/ticker')
            read.assert_not_called()
        self.assertAlmostEqual(remaining(30,clock=lambda:5),25)

    def test_history_excludes_future_and_previous_funding_epoch(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'events.jsonl'
            def row(t,epoch=1):return {'time':f'2026-12-15T00:00:{t:02d}+00:00','base':'1','cash':str(t),
                'equity_usdt':str(20+t),'capital_epoch':epoch,'decision':{'side':'HOLD','left_hz':0,'right_hz':0}}
            path.write_text('\n'.join(json.dumps(r) for r in (row(0),row(10),row(30),row(5,0))),encoding='utf-8')
            from datetime import datetime
            context=recent_execution(path,1,datetime.fromisoformat('2026-12-15T00:00:20+00:00').timestamp())
            self.assertEqual(context['samples'],2)
            image=np.zeros((180,320),dtype=np.float32);encoded=history_image(image,context)
            self.assertGreater(float(encoded.sum()),0)
            np.testing.assert_array_equal(encoded[:26],image[:26]);np.testing.assert_array_equal(encoded[38:],image[38:])

    def test_history_counts_inventory_movements_instead_of_order_intents(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'events.jsonl'
            rows = [
                (100, '2', '5', 'SELL'),
                (110, '2', '5', 'BUY'),  # Proposal without a fill
                (120, '1', '6', 'HOLD'), # Prior sell fills while holding
                (130, '1.5', '5.5', 'HOLD'),
            ]
            from datetime import datetime, timezone
            path.write_text('\n'.join(json.dumps({
                'time': datetime.fromtimestamp(t, timezone.utc).isoformat(),
                'base': base, 'cash': cash, 'equity_usdt': '7',
                'decision': {'side': side},
            }) for t, base, cash, side in rows), encoding='utf-8')
            context = recent_execution(path, now=130)
            self.assertEqual(context['inventory_sell_intervals'], 1)
            self.assertEqual(context['inventory_buy_intervals'], 1)
            self.assertAlmostEqual(context['hold_fraction'], 1 / 3)


if __name__=='__main__':unittest.main()
