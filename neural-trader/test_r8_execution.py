"""No private endpoints, real orders or changes to the live ledger."""
from datetime import datetime, timezone
from decimal import Decimal as D
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch
import json
import time

from bigone_client import PAIR, BigONE, MarketClockUnavailable
from decision_context import DecisionDeadlineExceeded
from entry_quality import assess, check_entry, price_range, wait_reason
from test_recent_filters import RULES
import trade_runner as runner

NOW=1800000032
BOUNDARY=NOW//60*60


def iso(ts):
    return datetime.fromtimestamp(ts,timezone.utc).isoformat()


def bars():
    # 100.00 at the last close. Every traded minute gains 10 ticks,
    # previous close to next low falls 5 ticks. One tick is 0.01.
    return [dict(time=iso(BOUNDARY-(61-i)*60),close=str(D(94)+D(i)/10),
                 low=str(D('93.85')+D(i)/10),volume='2') for i in range(61)]


def trade(px,age=3,side='ASK'):
    return dict(created_at=iso(NOW-age), price=str(px), taker_side=side, amount='0.2')


def evaluate(trades,history=None):
    return assess(PAIR,'99.97','100',2,history or bars(),trades,NOW)


class Evidence(TestCase):
    def test_last_and_nearest_sell_both_matter(self):
        self.assertEqual(price_range(bars(),NOW,D('.01')),(20,5))
        ok=evaluate([trade('100.03',1,'BID'),trade(100,2)])
        self.assertEqual(ok['status'],'NEAR')
        self.assertEqual(wait_reason(ok),'')
        for evidence in ([trade('100.04',1,'BID'),trade('99.99',2)],
                         [trade('100.05',4),trade(100,2,'BID')]):
            self.assertEqual(evaluate(evidence)['status'],'TOO_FAR')
        self.assertEqual(evaluate([trade(100,age=60)])['status'],'NO_RECENT_PRINT')
        self.assertEqual(evaluate([trade(100,1,'BID')])['status'],'NO_RECENT_SELL')
        self.assertEqual(evaluate([trade('100.30',-1),trade(100)])['status'],'NEAR')

    def test_rejects_inconsistent_inputs(self):
        for row in [dict(trade(100),asset_pair_name='KAS-USDT'),trade(100,-3),
                    trade('NaN'),trade('100.001'),trade(100,side='OTHER'),
                    dict(trade(100),amount='0'),dict(trade(100),created_at='no')]:
            with self.assertRaises(ValueError):evaluate([row])
        for field,value in [('time',iso(BOUNDARY)),('low','100.01'),('volume','-1')]:
            history=bars()
            history[-1][field]=value
            with self.assertRaises(ValueError):evaluate([trade(100)],history)
        data=bars()
        data[-1]['low']='1'
        self.assertEqual(price_range(data,NOW,D('.01')),(20,5))
        for row in data[-10:]:row['volume']='0'
        with self.assertRaises(ValueError):evaluate([trade(100)],data)

    def test_public_only_timeout_and_deadline_restored(self):
        client=BigONE()
        client.exchange_time=Mock(return_value=NOW)
        old=client.deadline=time.monotonic()+14
        payload=dict(asset_pair_name=PAIR,price='99.97',side='BID')
        def read(path):
            self.assertEqual(path,'/asset_pairs/PAXG-USDT/trades')
            self.assertLessEqual(client.deadline,time.monotonic()+2.5)
            return [trade(100)]
        client.request=Mock(side_effect=read)
        self.assertEqual(check_entry(client,payload,100,RULES,bars(),old)['status'],'NEAR')
        self.assertEqual(client.deadline,old)
        for exc in [TimeoutError(),RuntimeError('private_marker')]:
            client.request.side_effect=exc
            self.assertEqual(check_entry(client,payload,100,RULES,bars(),old),dict(status='UNAVAILABLE'))
            self.assertEqual(client.deadline,old)
        client.request.side_effect=MarketClockUnavailable('bad clock')
        with self.assertRaises(MarketClockUnavailable):check_entry(client,payload,100,RULES,bars(),old)
        with self.assertRaises(DecisionDeadlineExceeded):check_entry(client,payload,100,RULES,bars(),0)
        self.assertEqual(client.deadline,old)
        with self.assertRaises(ValueError):check_entry(client,dict(payload,side='ASK'),100,RULES,bars(),old)

    def test_cancel_guard_has_no_effect_on_sell_or_partial_fill(self):
        old=dict(price='100',side='BID')
        last=dict(filled_amount='0',is_open=False,state='CANCELLED')
        new=dict(old,price='99.96')
        self.assertEqual(runner.replacement_hold(old,D(0),last,new),runner.DEFER_REBID)
        self.assertFalse(runner.replacement_hold(old,D(0),last,dict(new,side='ASK')))
        self.assertFalse(runner.replacement_hold(old,D('.1'),dict(last,filled_amount='.1'),new))
        self.assertIn('成交',runner.replacement_hold(old,D(0),dict(last,filled_amount='.1'),new))


class Engine(TestCase):
    def decide(self,prints,side='BUY',pending=None):
        root=Path(self.enterContext(TemporaryDirectory()))
        ledger=runner.Ledger(root,False)
        ledger.initialize(D(100))
        ledger.state['reward_reference_equity']='21'
        ledger.enabled=(PAIR,)
        if side=='SELL':ledger.state.update(base='.1',cash='11')
        if pending:ledger.state['pending']=pending
        engine=runner.MultiEngine.__new__(runner.MultiEngine)
        engine.directory,engine.ledger=root,ledger
        engine.client=Mock(deadline=None)
        client=engine.client
        client.candles.return_value=bars()
        client.request.return_value=prints
        client.exchange_time.return_value=NOW
        client.rules.return_value=dict(RULES)
        client.ticker.return_value=(D('100'),D('100.04'))
        engine.books={PAIR:ledger}
        engine.events={PAIR:root/'events-PAXG.jsonl'}
        engine.updates=Mock()
        signal=dict(side=side,pair=PAIR,input_bid='100',input_ask='100.04',
                    limit_offset_bps=45,evidence_confidence=.93,allocation_fraction=.4,
                    trade_constraints={},sizing_strength=.4,observation_cursor=300)
        engine.analyze=Mock(return_value=(dict(eligible=True,enabled=True,side=side,edge_pct=.1),signal,bars()))
        with patch.object(runner.pf,'book',return_value=(D(100),D('100.04'),D(50))) as book, \
                patch.object(runner,'ROOT',root),patch('builtins.print'):
            started=time.monotonic()
            self.assertTrue(engine.decide(started,started+20))
        client.create.assert_not_called()
        return json.loads((root/'events.jsonl').read_text(encoding='utf8')),ledger.state,client,book

    def test_distant_limit_is_not_an_order_or_a_fill(self):
        event,state,client,_=self.decide([trade('100.10')])
        d=event['decision']
        self.assertEqual(d['entry_quality']['status'],'TOO_FAR')
        self.assertTrue(d['watch_only'])
        self.assertEqual((d['side'],d['pending_order_action']),('HOLD','NONE'))
        self.assertEqual(d['raw_signal'],'BUY')
        self.assertIsNone(event['order'])
        self.assertFalse(state['pending'])
        self.assertEqual(state['daily_orders'],{})
        self.assertFalse(d['selection']['eligible'])
        self.assertEqual(D(state['cash']),D('21'))

    def test_near_order_keeps_neural_price_amount_and_post_only(self):
        event,state,client,_=self.decide([trade('100.01')])
        d=event['decision']
        self.assertEqual(d['entry_quality']['status'],'NEAR')
        self.assertEqual(d['pending_order_action'],'NEW')
        self.assertTrue(event['order']['post_only'])
        self.assertEqual(event['order']['price'],d['proposed_price'])
        self.assertLessEqual(D(event['order']['price']),D(d['buy_ceiling']))
        self.assertEqual(event['order']['amount'],d['proposed_amount'])
        self.assertIsNotNone(state['pending'])
        self.assertEqual(sum(state['daily_orders'].values()),1)

    def test_exit_and_cancel_are_independent_of_tape_availability(self):
        event,_,client,_=self.decide([],side='SELL')
        client.request.assert_not_called()
        self.assertEqual(event['order']['side'],'ASK')
        intent=dict(payload=dict(asset_pair_name=PAIR,price='102',side='BID',amount='.04'))
        event,state,client,book=self.decide([],pending=intent)
        self.assertEqual(event['decision']['pending_order_action'],'CANCEL')
        self.assertTrue(event['decision']['deferred_rebid'])
        self.assertTrue(event['decision']['cancel_zero_fill'])
        self.assertFalse(state['pending'])
        self.assertIsNone(event['order'])
        client.request.assert_not_called()
        self.assertEqual(book.call_count,1)
