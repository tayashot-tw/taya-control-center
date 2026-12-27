"""Offline tests, no BigONE connections."""
import copy
import json
from decimal import Decimal as D
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import torch

import fill_memory
from gpu_fly import GPUFly
from test_live import account, MockExchange, RULES
from neural_policy import decode_activity
from trade_runner import Ledger, execute, reconcile, paper_open, paper_poll, main


def passive(side='ASK'):
    return {'type':'LIMIT','asset_pair_name':'PAXG-USDT','side': side, 'post_only': True, 'immediate_or_cancel': False,
            'price': '1.5565', 'amount': '1.4000'}


class FillMemoryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)
        self.ledger = Ledger(self.path, True)
        self.ledger.initialize(D('1.6'), account(), 'fake',{'id':'fixture','PAXG':'13'})
        self.state = self.ledger.state
        self.state['reward_reference_equity'] = '20.7584'
        self.state['capital_epoch'] = 1

    def batch(self, clock=400, last=0, bid='1.50', ask='1.51'):
        return fill_memory.evaluate(self.state, last, bid, ask, clock)

    def register(self):
        intent = {'payload': passive(), **fill_memory.origin(self.state, 300)}
        fill_memory.record_fill(self.state, intent, D('12'), D('1.55'), 100)

    def test_wait_for_midpoint_and_use_net_inventory_only(self):
        self.register()
        before = copy.deepcopy(self.state)
        self.assertEqual(self.batch(399.99)['retain'], {300})
        self.assertEqual(self.batch(400)['scored'][0]['markout_usdt'], '0.045')
        self.assertGreater(self.batch(400)['scored'][0]['value'], 0)
        self.assertLess(self.batch(490, bid='1.6', ask='1.601')['scored'][0]['value'], 0)
        self.assertEqual(self.batch(400, bid='1.50', ask='1.60')['scored'], [])
        self.assertEqual(self.batch(491)['expired'], 1)
        self.assertEqual(self.batch(99)['expired'], 1)
        self.assertEqual(before, self.state)

    def test_epoch_reset_duplicate_and_manual_exit_are_not_trained(self):
        fill_memory.record_fill(self.state, {'payload': passive()}, D(12), D('1.55'), 100)
        self.assertNotIn('unscored_fills', self.state)
        self.register()
        self.assertEqual(self.batch(last=1)['scored'], [])
        self.state['capital_epoch'] = 2
        self.assertEqual(self.batch()['scored'], [])
        self.assertEqual(self.batch()['expired'], 1)

    def test_open_order_keeps_tag_across_holds_and_cancel_drops_unfilled(self):
        self.state['pending'] = {'payload': passive(), **fill_memory.origin(self.state, 300)}
        for now in (400, 1000, 5700):
            batch = self.batch(now)
            self.assertEqual(batch['retain'], {300})
            self.assertEqual(batch['scored'], [])
        self.state['pending'] = None
        self.assertFalse(self.batch(5800)['retain'])

    def test_partial_rechecks_and_final_fill_survive_restart(self):
        client = MockExchange(self.ledger)
        client.create = lambda order: None
        def lookup(cid):
            return {**passive(),'client_order_id':cid,'id':'123', 'asset_pair_name':'PAXG-USDT',
                    'filled_amount':str(client.filled),
                    'state':'PENDING' if client.filled < D('1.4') else 'FILLED'}
        client.lookup = lookup
        client.filled = D(0)
        execute(client, self.ledger, passive(), observation_cursor=300)
        self.assertNotIn('unscored_fills', self.state)
        client.filled = D('.4')
        client.account = account('12.6', '.6213548')
        with patch('trade_runner.time.time',return_value=100):
            reconcile(client, self.ledger, cancel_open=False)
            reconcile(client, self.ledger, cancel_open=False)
        reopened = Ledger(self.path, True)
        client.filled = D('1.4')
        client.account = account('11.6', '2.1747418')
        with patch('trade_runner.time.time', return_value=160):
            reconcile(client, reopened, cancel_open=False)
        self.state = reopened.state
        first = self.batch(400)
        self.assertEqual(first['retain'], {300})
        self.assertEqual(first['last_seq'], 1)
        self.assertEqual(D(first['scored'][0]['delta_base']), D('-.4'))
        second = self.batch(460, last=first['last_seq'])
        self.assertEqual(len(second['scored']), 1)
        self.assertEqual(second['last_seq'], 2)
        self.assertEqual(second['scored'][0]['cursor'], 300)
        self.assertEqual(D(second['scored'][0]['delta_base']), D('-1'))
        self.assertEqual(D(second['scored'][0]['delta_cash']), D('1.553387'))
        self.assertFalse(second['retain'])

    def test_paper_resting_price_fee_and_order_identity(self):
        paper = Ledger(self.path/'paper', False)
        paper.initialize(D('1.6'))
        paper.state.update(cash='10',base='0',reward_reference_equity='10')
        paper_open(paper, passive('BID'), D('1.55'), D('1.57'), observation_cursor=300)
        self.assertIsNotNone(paper.state['pending'])
        paper_poll(paper, D('1.52'), D('1.53'))
        self.assertEqual(paper.inventory(), (D('1.3972'), D('7.8209')))
        self.assertEqual(paper.state['unscored_fills'][0]['cursor'], 300)
        batch = fill_memory.evaluate(paper.state, 0, '1.5565', '1.5565',
                                     paper.state['unscored_fills'][0]['observed_at'] + 310)
        self.assertLess(batch['scored'][0]['value'], 0)
        paper_open(paper,passive('BID'),D('1.51'),D('1.52'),observation_cursor=600)
        self.assertIsNone(paper.state['pending'])
        self.assertEqual(paper.inventory(), (D('1.3972'), D('7.8209')))
        self.assertEqual(paper.state['fill_sequence'], 1)

    def test_reward_changes_only_tagged_synapses_and_never_replays(self):
        brain = GPUFly.__new__(GPUFly)
        brain.weight = torch.ones(4)
        brain.baseline = brain.weight.clone()
        brain.plastic = torch.arange(4)
        brain.reward_plastic = torch.tensor([True, True, False, False])
        brain.order_traces = {300:torch.tensor([1.,0.,1.,0.]), 600:torch.ones(4)}
        self.register()
        report = brain.apply_fill_credit(self.batch())
        self.assertEqual(report['matched_fills'], 1)
        self.assertEqual(report['updated_synapses'], 1)
        self.assertLess(brain.weight[0], 1.)
        torch.testing.assert_close(brain.weight[1:], torch.ones(3))
        # Checkpoint survived but ledger still contains the scored fill.
        self.assertEqual(brain.apply_fill_credit(self.batch(last=brain.last_fill_seq))['matched_fills'],0)
        self.assertFalse(brain.order_traces)
        self.register()
        self.assertEqual(brain.apply_fill_credit(self.batch(last=brain.last_fill_seq))['missing_traces'],1)
        self.register()
        brain.order_traces[300] = torch.tensor([1.,0.,1.,0.])
        batch = self.batch(last=brain.last_fill_seq, bid='1.62', ask='1.63')
        self.assertEqual(brain.apply_fill_credit(batch)['updated_synapses'], 1)
        self.assertLess(brain.weight[2], 1.)

    def test_mocked_paper_runner_persists_origin_and_both_quotes(self):
        directory = self.path/'isolated-paper'
        directory.mkdir()
        paper=Ledger(directory,False)
        paper.initialize(D('1.56'))
        paper.state.update(base='0',cash='0',positions={'KAS':'13'})
        paper.save()
        with patch('trade_runner.PAPER',directory),patch('trade_runner.ROOT',self.path), \
             patch('trade_runner.ACTIVE_DIR',None),patch('sys.argv',['trade_runner.py','--once']), \
             patch('trade_runner.BigONE') as exchange,patch('trade_runner.ExternalMarkets') as ext, \
             patch('gpu_fly.GPUFly') as gpu,patch('builtins.print'):
            public = exchange.return_value
            public.exchange_time.return_value = 1800000002.0
            public.rules.side_effect = lambda p='PAXG-USDT':dict(RULES,name=p)
            public.rules_for.side_effect = lambda pairs:{p:dict(RULES,name=p) for p in pairs}
            public.request.return_value={'bids':[{'price':'1.56','quantity':'100'}],
                                         'asks':[{'price':'1.57','quantity':'100'}]}
            public.ticker.return_value = D('1.56'), D('1.57')
            public.candles.return_value = [{'time':'2026-12-19T11:55:00Z','close':'1.56'}]*61
            ext.return_value.snapshot.return_value = {'sources':{}}
            gpu.return_value.last_fill_seq = 0
            gpu.return_value.observe.return_value = {
                **decode_activity(10,0,2, sell_only=True), 'observation_cursor':300}
            main()
            public.create.assert_not_called()
            public.balances.assert_not_called()
            self.assertEqual(gpu.return_value.observe.call_args.kwargs['credit_batch']['scored'], [])
        row = json.loads((directory/'events.jsonl').read_text(encoding='utf8'))
        self.assertEqual((row['mark_bid'],row['mark_ask']),('1.56','1.57'))
        self.assertEqual(row['decision']['input_bid'],'1.56')
        persisted = Ledger(directory,False).state
        self.assertEqual(persisted['pending']['origin']['cursor'],300)
        self.assertNotIn('origin',persisted['pending']['payload'])
        self.assertNotIn('origin',row['order'])


if __name__ == '__main__':
    unittest.main()
