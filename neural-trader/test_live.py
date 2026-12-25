"""Offline execution tests. Never use a real authenticated client."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from bigone_client import D, PAIR, plan
from trade_runner import Ledger, execute, reconcile, paper_fill, profit_exit, paper_open, paper_poll, pending_policy, cancel_pending, main

RULES = {'base_scale':4,'quote_scale':4,'min_quote_value':'2','max_quote_value':'500000'}


def account(base='13', cash='0'):
    return {k:{'free':D(v),'total':D(v)} for k,v in [('PAXG',base),('USDT',cash)]}


class MockExchange:
    def __init__(self,ledger,fail=False,partial=False):
        self.ledger = ledger
        self.account = account()
        self.fail,self.partial = fail,partial
        self.sent = []

    def balances(self):
        return self.account

    def create(self,payload):
        persisted = json.loads(self.ledger.path.read_text(encoding='utf-8'))
        assert persisted['pending']['payload'] == payload
        self.sent.append(payload)
        if self.fail:
            raise TimeoutError('Outcome unknown')
        amount = D(payload['amount']) / (2 if self.partial else 1)
        self.filled = amount
        price = D(payload['price'])
        self.account = account(str(D('13')-amount),str(amount*price*D('.999')))
        return {}

    def lookup(self,cid):
        return {**self.ledger.state['pending']['payload'],'client_order_id':cid,'asset_pair_name':PAIR,'id':'123',
                'state':'CANCELLED' if self.partial else 'FILLED','filled_amount':str(self.filled)}


class LiveChecks(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.ledger = Ledger(Path(self.temp.name),True)
        self.ledger.initialize(D('1.6'),account(),'test-key',{'id':'fixture','PAXG':'13'})

    def tearDown(self):
        self.temp.cleanup()

    def sell(self):
        return plan('SELL',D(13),D(0),D('1.6'),D('1.61'),RULES)

    def test_sell_reconciles_actual_fees(self):
        client = MockExchange(self.ledger)
        execute(client,self.ledger,self.sell())
        self.assertIsNone(self.ledger.state['pending'])
        self.assertEqual(len(client.sent),1)
        self.assertEqual(self.ledger.inventory()[0],client.account['PAXG']['total'])
        self.assertEqual(self.ledger.inventory()[1],client.account['USDT']['total'])

    def test_partial_fill_reconciles(self):
        client = MockExchange(self.ledger,partial=True)
        execute(client,self.ledger,self.sell())
        self.assertIsNone(self.ledger.state['pending'])
        self.assertEqual(self.ledger.inventory()[0],D(13)-client.filled)

    def test_timeout_persists_and_blocks_resubmit(self):
        client = MockExchange(self.ledger,fail=True)
        with self.assertRaises(TimeoutError):
            execute(client,self.ledger,self.sell())
        with self.assertRaises(RuntimeError):
            execute(client,self.ledger,self.sell())
        self.assertEqual(len(client.sent),1)
        reopened = Ledger(Path(self.temp.name),True)
        self.assertIsNotNone(reopened.state['pending'])

    def test_unknown_lookup_never_clears_pending(self):
        client = MockExchange(self.ledger,fail=True)
        with self.assertRaises(TimeoutError):
            execute(client,self.ledger,self.sell())
        with patch.object(client,'lookup',side_effect=RuntimeError('Not found')):
            with self.assertRaises(RuntimeError):
                reconcile(client,self.ledger)
        self.assertIsNotNone(self.ledger.state['pending'])

    def test_extra_deposit_stops(self):
        client = MockExchange(self.ledger)
        client.account = account('14')
        with self.assertRaises(RuntimeError):
            execute(client,self.ledger,self.sell())
        self.assertEqual(client.sent,[])

    def test_no_spend_when_only_paxg_available(self):
        self.assertIsNone(plan('BUY',D(13),D(0),D('1.6'),D('1.61'),RULES))
        self.assertIsNone(plan('HOLD',D(13),D(100),D('1.6'),D('1.61'),RULES))

    def test_precision_and_cap(self):
        payload = self.sell()
        self.assertEqual(len(payload['amount'].split('.')[1]),4)
        self.assertLessEqual(D(payload['amount'])*D(payload['price']),D(5))
        self.assertTrue(payload['immediate_or_cancel'])

    def test_profit_is_gain_not_total_equity(self):
        self.ledger.state.update(base='0',cash='1000')
        self.assertIsNone(self.ledger.stop_reason(D('1.6'),D(2)))
        self.ledger.state['cash'] = '1020.8'
        self.assertEqual(self.ledger.stop_reason(D('1.6'),D(2)),'profit_target_1000_usdt')

    def test_dust_and_zero_stop(self):
        self.ledger.state.update(base='0.1',cash='0.1')
        self.assertEqual(self.ledger.stop_reason(D('1.6'),D(2)),'below_minimum_order_value')
        self.ledger.state.update(base='0',cash='0')
        self.assertEqual(self.ledger.stop_reason(D('1.6'),D(2)),'capital_exhausted')

    def test_stale_quote_cannot_submit(self):
        client = MockExchange(self.ledger)
        with self.assertRaises(RuntimeError):
            execute(client,self.ledger,self.sell(),quote_at=0)
        self.assertEqual(client.sent,[])

    def test_profit_exit_sells_to_dust_then_halts(self):
        paper = Ledger(Path(self.temp.name)/'paper',False)
        paper.path.parent.mkdir()
        paper.initialize(D('1.6'))
        paper.state.update(base='700',cash='0')
        class PublicOnly:
            def ticker(self):
                return D('1.6'),D('1.61')
        profit_exit(PublicOnly(),paper,RULES)
        self.assertEqual(paper.state['halt_reason'],'profit_target_exit_complete_with_possible_dust')
        self.assertLess(paper.inventory()[0]*D('1.6'),D(2))
        self.assertGreater(paper.inventory()[1],D(1000))

    def test_initial_budget_rejects_insufficient_funds(self):
        other = Ledger(Path(self.temp.name)/'other.json',True)
        # No save occurs because the account must be rejected before initialization.
        with self.assertRaises(ValueError):
            other.initialize(D('1.6'),account('12.99'),'key',{'id':'fixture','PAXG':'13'})

    def test_extra_paxg_stays_outside_budget_after_sell(self):
        directory=Path(self.temp.name)/'extra'
        directory.mkdir()
        ledger=Ledger(directory,True)
        ledger.initialize(D('1.6'),account('13.80049204'),'key',{'id':'fixture','PAXG':'13'})
        self.assertEqual(ledger.inventory(),(D(13),D(0)))
        client=MockExchange(ledger)
        client.account=account('13.80049204')
        def sell(payload):
            client.filled=D(payload['amount'])
            client.account=account(str(D('13.80049204')-client.filled),
                str(client.filled*D(payload['price'])*D('.999')))
        client.create=sell
        payload=plan('SELL',*ledger.inventory(),D('1.6'),D('1.61'),RULES)
        execute(client,ledger,payload)
        self.assertEqual(client.account['PAXG']['total']-ledger.inventory()[0],D('.80049204'))

    def test_buy_reconciles_fees_without_extra_capital(self):
        self.ledger.state.update(base='10',cash='4.7952',
                                 expected_account={'PAXG':'10','USDT':'4.7952'})
        self.ledger.save()
        client = MockExchange(self.ledger)
        client.account = account('10','4.7952')
        def buy(payload):
            client.sent.append(payload)
            amount = D(payload['amount'])
            client.filled = amount
            client.account = account(str(D(10)+amount),
                str(D('4.7952')-amount*D(payload['price'])*D('1.001')))
        client.create = buy
        payload = plan('BUY',D(10),D('4.7952'),D('1.6'),D('1.61'),RULES)
        execute(client,self.ledger,payload)
        self.assertGreaterEqual(self.ledger.inventory()[1],0)
        self.assertIsNone(self.ledger.state['pending'])

    def test_passive_limit_remains_open_until_new_decision(self):
        client=MockExchange(self.ledger)
        payload={**self.sell(),'post_only':True,'immediate_or_cancel':False,'price':'1.6500'}
        cancelled=[False]
        def create(order):
            client.sent.append(order)
        def lookup(cid):
            return {**payload,'id':'123','client_order_id':cid,'asset_pair_name':PAIR,
                    'state':'CANCELLED' if cancelled[0] else 'PENDING','filled_amount':'0'}
        client.create=create
        client.lookup=lookup
        client.cancel=lambda cid:cancelled.__setitem__(0,True)
        execute(client,self.ledger,payload)
        self.assertFalse(cancelled[0])
        self.assertIsNotNone(self.ledger.state['pending'])
        self.assertEqual(pending_policy(self.ledger.state['pending'],{'side':'HOLD'},None),'KEEP')
        self.assertEqual(pending_policy(self.ledger.state['pending'],{'side':'SELL'},payload),'KEEP')
        self.assertEqual(pending_policy(self.ledger.state['pending'],{'side':'SELL'},None),'KEEP')
        one_tick = {**payload, 'price': str(D(payload['price']) + D('0.0001'))}
        self.assertEqual(pending_policy(self.ledger.state['pending'],{'side':'SELL'},one_tick,4),'KEEP')
        partial = {**self.ledger.state['pending'], 'remaining_amount': str(D(payload['amount']) / 2)}
        self.assertEqual(pending_policy(partial,{'side':'SELL'},one_tick,4),'KEEP')
        changed={**payload,'price':'1.6600'}
        self.assertEqual(pending_policy(self.ledger.state['pending'],{'side':'SELL'},changed),'CANCEL')
        self.assertEqual(pending_policy(self.ledger.state['pending'],{'side':'BUY'},{**payload,'side':'BID'}),'CANCEL')
        cancel_pending(client,self.ledger)
        self.assertTrue(cancelled[0])
        self.assertEqual(len(client.sent),1)
        self.assertIsNone(self.ledger.state['pending'])
        self.assertEqual(self.ledger.inventory(),(D(13),D(0)))

    def test_reprice_within_fee_keeps_queue_but_honors_risk_reductions(self):
        for direction,side,sign in [('SELL','ASK',-1),('BUY','BID',1)]:
            current={'payload':{'side':side,'price':'1.5000','amount':'6'},'remaining_amount':'4'}
            decision={'side':direction,'maker_fee_rate':'0.002'}
            def quote(step,amount='5'):
                return {'side':side,'price':str(D('1.5')+sign*step),'amount':amount}
            self.assertEqual(pending_policy(current,decision,quote(D('.003')),4),'KEEP')
            self.assertEqual(decision['keep_reason'],'REPRICE_WITHIN_MAKER_FEE')
            for step,amount in [('.0031','5'),('-.001','5'),('.001','3')]:
                self.assertEqual(pending_policy(current,dict(side=direction,maker_fee_rate='.002'),
                                                quote(D(step),amount),4),'CANCEL')

    def test_paper_does_not_fill_outside_limit(self):
        paper=Ledger(Path(self.temp.name)/'paper-limit',False)
        paper.path.parent.mkdir()
        paper.initialize(D('1.6'))
        paper.state.update(base='13',cash='0')
        payload={**self.sell(),'price':'1.6500','post_only':True,'immediate_or_cancel':False}
        result=paper_open(paper,payload,D('1.6'),D('1.61'))
        self.assertIn('保留',result)
        self.assertIsNotNone(paper.state['pending'])
        self.assertEqual(paper.inventory(),(D(13),D(0)))
        result=paper_poll(paper,D('1.66'),D('1.67'))
        self.assertIn('成交',result)
        self.assertIsNone(paper.state['pending'])

    def test_partial_open_order_deltas_are_not_counted_twice(self):
        client=MockExchange(self.ledger)
        payload={**self.sell(),'post_only':True,'immediate_or_cancel':False}
        cancelled=[False]
        def create(order):
            client.sent.append(order)
            amount=D(order['amount'])/2
            client.filled=amount
            client.account=account(str(D(13)-amount),str(amount*D(order['price'])*D('.999')))
        client.create=create
        client.lookup=lambda cid:{**payload,'id':'123','client_order_id':cid,'asset_pair_name':PAIR,
            'state':'CANCELLED' if cancelled[0] else 'PENDING','filled_amount':str(client.filled)}
        client.cancel=lambda cid:cancelled.__setitem__(0,True)
        execute(client,self.ledger,payload)
        first=self.ledger.inventory()
        reconcile(client,self.ledger,cancel_open=False)
        self.assertEqual(self.ledger.inventory(),first)
        self.assertIsNotNone(self.ledger.state['pending'])
        cancel_pending(client,self.ledger)
        self.assertEqual(self.ledger.inventory(),first)
        self.assertIsNone(self.ledger.state['pending'])

    def test_fill_racing_cancel_is_reconciled_without_another_order(self):
        client=MockExchange(self.ledger)
        payload={**self.sell(),'post_only':True,'immediate_or_cancel':False}
        done=[False]
        client.create=lambda order:client.sent.append(order)
        client.lookup=lambda cid:{**payload,'id':'123','client_order_id':cid,'asset_pair_name':PAIR,
            'state':'FILLED' if done[0] else 'PENDING',
            'filled_amount':payload['amount'] if done[0] else '0'}
        def cancel(cid):
            done[0]=True
            amount=D(payload['amount'])
            client.account=account(str(D(13)-amount),str(amount*D(payload['price'])*D('.999')))
            raise RuntimeError('Already filled')
        client.cancel=cancel
        execute(client,self.ledger,payload)
        cancel_pending(client,self.ledger)
        self.assertIsNone(self.ledger.state['pending'])
        self.assertEqual(len(client.sent),1)
        self.assertEqual(self.ledger.state['last_order']['state'],'FILLED')

    def test_open_locked_inventory_is_not_a_loss(self):
        client=MockExchange(self.ledger)
        payload={**self.sell(),'post_only':True,'immediate_or_cancel':False}
        def create(order):
            client.sent.append(order)
            client.account={'PAXG':{'free':D(13)-D(order['amount']),'total':D(13)},
                            'USDT':{'free':D(0),'total':D(0)}}
        client.create=create
        client.lookup=lambda cid:{**payload,'id':'123','client_order_id':cid,'asset_pair_name':PAIR,
                                 'state':'PENDING','filled_amount':'0'}
        execute(client,self.ledger,payload)
        self.assertEqual(self.ledger.inventory(),(D(13),D(0)))
        self.assertIsNotNone(self.ledger.state['pending'])

    def test_cashless_buy_blocked_before_network(self):
        client=MockExchange(self.ledger)
        payload={**self.sell(),'side':'BID'}
        with patch.object(client,'balances') as balances:
            with self.assertRaises(RuntimeError):
                execute(client,self.ledger,payload)
            balances.assert_not_called()
        self.assertEqual(client.sent,[])

    def test_both_zero_stops_before_network(self):
        self.ledger.state.update(base='0',cash='0')
        client=MockExchange(self.ledger)
        with patch.object(client,'balances') as balances:
            with self.assertRaises(RuntimeError):
                execute(client,self.ledger,self.sell())
            balances.assert_not_called()
        self.assertEqual(self.ledger.state['halt_reason'],'capital_exhausted')
        self.assertEqual(client.sent,[])

    def test_zero_inventory_startup_does_not_prompt_or_create_client(self):
        self.ledger.state.update(base='0',cash='0')
        self.ledger.save()
        with patch('trade_runner.LEGACY',self.ledger.path.parent/'legacy'),patch('trade_runner.PREVIOUS',self.ledger.path.parent/'previous'),patch('trade_runner.LIVE',self.ledger.path.parent),patch('trade_runner.ACTIVE_DIR',None),\
             patch('sys.argv',['trade_runner.py','--live']),\
             patch('trade_runner.getpass.getpass') as prompt,patch('trade_runner.BigONE') as client:
            main()
            prompt.assert_not_called()
            client.assert_not_called()
        updated=json.loads(self.ledger.path.read_text(encoding='utf-8'))
        self.assertEqual(updated['halt_reason'],'capital_exhausted')


if __name__ == '__main__':
    unittest.main()
