"""Past-only dual market filters; all exchange and GPU inputs are local fakes."""
import json
import tempfile
import unittest
from datetime import datetime,timezone
from pathlib import Path
from unittest.mock import Mock,patch

from bigone_client import D,PAIR,PAIRS
from decision_context import recent_execution
import portfolio as pf
import trade_runner as tr

RULES=dict(name=PAIR,base_scale=4,quote_scale=2,min_quote_value='1',max_quote_value='500000',
           maker_fee_rate='.002',taker_fee_rate='.002')
def stamp(t):
    return datetime.fromtimestamp(t,timezone.utc).isoformat()

def row(i):
    return dict(pair=PAIR,capital_epoch=2,base='0',cash='21',equity_usdt='21',candle=stamp(i*60),
                time=stamp(i*60+61),mark_bid='100',mark_ask='100.1',
                decision=dict(side='HOLD',raw_side='BUY',directional_strength=.25))

def bars(direction=1):
    return [dict(close=str(100+i*direction),time=stamp(60*i)) for i in range(61)]

class RecentFilters(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.path=self.root/'events.jsonl'

    def baseline(self,rows):
        self.path.write_text('\n'.join(json.dumps(r) for r in rows),encoding='utf8')
        return recent_execution(self.path,2,now=1300,pair=PAIR,candle=stamp(20*60))['buy_baseline']

    def test_closed_distinct_minutes_not_repeated_observations(self):
        rows=[row(i) for i in range(5,20)]
        self.assertEqual(self.baseline(rows*2),dict(minutes=15,buys=15,median_buy=.25,persistent=True))
        for item in rows[:4]:
            item['decision']['raw_side']='HOLD'
        self.assertFalse(self.baseline(rows)['persistent'])
        rows[3]['decision']['raw_side']='BUY'
        self.assertTrue(self.baseline(rows)['persistent'])

    def test_same_candle_future_epoch_bad_spread_and_other_market_are_excluded(self):
        rows=[row(i) for i in range(5,21)]
        rows[0]['capital_epoch']=1
        rows[1]['pair']=PAIRS[1]
        rows[2]['time']=stamp(1350)
        rows[3]['mark_bid']='50'
        self.assertEqual(self.baseline(rows)['minutes'],11)

    def result(self,side='BUY',strength=.25,direction=1):
        decision=dict(side=side,directional_strength=strength,allocation_fraction=.3,
                      limit_offset_bps=15,evidence_confidence=.9,sizing_strength=.3,trade_constraints={},
                      recent_execution_context={'buy_baseline':dict(persistent=True,median_buy=.25)})
        return pf.rank(decision,D(1),D(21),(D(100),D('100.1'),D(100)),RULES,bars(direction))

    def test_weak_buy_veto_does_not_flip_or_block_stronger_buy(self):
        r,p,m=self.result()
        self.assertTrue(m['weak_repeated_buy'])
        self.assertIsNone(p)
        r,p,m=self.result(strength=.4)
        self.assertTrue(r['eligible'])
        self.assertEqual(p['side'],'BID')
        self.assertTrue(p['post_only'])
        self.assertGreater(r['cost_pct'],.5)

    def test_falling_market_is_not_positive_edge_or_a_sell_veto(self):
        r,p,m=self.result(direction=-1,strength=.4)
        self.assertFalse(r['eligible'])
        self.assertLess(m['trend_pct'],0)
        r,p,m=self.result(direction=-1,side='SELL')
        self.assertTrue(r['eligible'])
        self.assertEqual(p['side'],'ASK')

    def test_confirm_bad_ticker_before_valuation(self):
        client=Mock()
        client.ticker.return_value=D('2295.22'),D('3627.91')
        with patch.object(pf,'book',return_value=(D(3626),D(3628),D(100))) as book:
            self.assertEqual(pf.confirmed_mark(client,PAIR),(D(3626),D(3628)))
            book.assert_called_once_with(client,PAIR)

    def test_wide_spread_skips_model_and_keeps_pending(self):
        ledger=tr.Ledger(self.root,False)
        ledger.initialize(D(3626))
        ledger.enabled=PAIRS
        engine=tr.MultiEngine.__new__(tr.MultiEngine)
        engine.ledger=ledger
        engine.directory=self.root
        engine.client=Mock()
        engine.client.candles.return_value=bars()
        engine.client.ticker.return_value=D(3626),D(3628)
        engine.client.rules_for.side_effect=lambda pairs:{p:dict(RULES,name=p) for p in pairs}
        engine.books={p:ledger for p in PAIRS}
        engine.refs={p:Mock() for p in PAIRS}
        engine.brain={p:Mock() for p in PAIRS}
        engine.events={p:self.root/(p+'.jsonl') for p in PAIRS}
        engine.updates=Mock()
        pending={'payload':{'asset_pair_name':PAIR,'side':'BID','price':'3600','amount':'.001'}}
        ledger.state['pending']=pending
        with patch.object(tr,'ROOT',self.root),patch('builtins.print'),patch.object(
                pf,'book',return_value=(D('2295.22'),D('3627.91'),D(100))),patch.object(
                tr.fill_memory,'evaluate') as credit,patch.object(tr,'cancel_pending') as cancel:
            start=tr.time.monotonic()
            self.assertTrue(engine.decide(start,start+30))
            cancel.assert_not_called()
            credit.assert_not_called()
        for p in PAIRS:
            engine.brain[p].observe.assert_not_called()
            engine.brain[p].save.assert_not_called()
            event=json.loads(engine.events[p].read_text('utf8'))
            self.assertFalse(event['decision']['selection']['eligible'])
            self.assertEqual(event['decision']['side'],'HOLD')
            self.assertIsNone(event['order'])
        self.assertEqual(ledger.state['pending'],pending)
        self.assertEqual(ledger.state['last_decision']['pending_order_action'],'KEEP')
