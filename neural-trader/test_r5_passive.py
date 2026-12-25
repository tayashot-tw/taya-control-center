import json,tempfile,time
from decimal import Decimal as D
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch
import portfolio as pf, dashboard, trade_runner as runner
from bigone_client import PAIR,PAIRS
from test_recent_filters import RULES

class PassiveOrders(TestCase):
    def rank(self,side='BUY',rate='.0004',fee='.002',depth='100'):
        d={'side':side,'limit_offset_bps':45,'evidence_confidence':.90,
           'allocation_fraction':.3,'trade_constraints':{},'sizing_strength':.3}
        return pf.rank(d,D(1),D(20),(D('100'),D('100.1'),D(depth)),
                       dict(RULES,maker_fee_rate=fee,taker_fee_rate=fee),
                       [{'close':str((1+D(rate))**i)} for i in range(61)])
    def test_price_improves_but_preserves_tick_after_fees(self):
        row,p,m=self.rank()
        self.assertTrue(p['post_only'])
        self.assertFalse(p['immediate_or_cancel'])
        self.assertLessEqual(D(p['price']),100)
        self.assertGreater(D(p['price']),D('99.60'))
        self.assertGreaterEqual(D(m['scenario_bid'])*D('.998')**2-D(p['price']),D('.01'))
        self.assertGreater(row['net_room_pct'],0)
        self.assertIsNone(self.rank(fee='.005')[1])
        self.assertIsNone(self.rank(depth='.8')[1])
        self.assertIsNone(self.rank(rate='-.001')[1])
        self.assertIsNone(self.rank(rate='0')[1])
    def test_sell_on_weakness_never_crosses(self):
        row,p,m=self.rank('SELL','-.001')
        self.assertTrue(p['post_only'])
        self.assertEqual(p['side'],'ASK')
        self.assertEqual(D(p['price']),D('100.1'))
    def test_no_keep_above_new_ceiling(self):
        pending=dict(payload=dict(price='100',side='BID',amount='.05'))
        self.assertEqual(runner.pending_policy(pending,dict(side='BUY',buy_ceiling='99.98'),None),'CANCEL')
        self.assertEqual(runner.pending_policy(pending,dict(side='HOLD'),None),'KEEP')

class DualSnapshots(TestCase):
    def test_each_market_independent_and_private_fields_excluded(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)
            ledger=dict(live=True,capital_epoch=2,comparison_time=100,last_decision={'decision_slot':80})
            for pair,price in zip(PAIRS,['3600','.02001']):
                record=dict(pair=pair,live=True,capital_epoch=2,candle='2026-12-21T11:00:00Z',
                            decision=dict(decision_slot=80,proposed_price=price,raw_side='BUY',side='HOLD',secret='secret'))
                (path/('events-'+pair.split('-')[0]+'.jsonl')).write_text(json.dumps(record))
            for pair,price in zip(PAIRS,['3600','.02001']):
                row=dashboard.pair_readout(path,pair,ledger)
                self.assertEqual(row['proposed_price'],price)
                self.assertEqual(row['action'],'HOLD')
                self.assertNotIn('secret',row)
            ledger['last_decision']['decision_slot']=100
            self.assertFalse(dashboard.pair_readout(path,PAIR,ledger))

    def test_quote_is_bounded_and_timestamps_are_per_market(self):
        bar=dict(time='2026-12-21T11:00:00Z',close='1.04',open=1,high=1.05,low=.95,secret=True)
        q=dashboard.dual_quote(dict(time=110,ticker=dict(bid='1',ask='1.1',secret=True),
                  candles=[bar]*90,daily=[bar]*100,h1_error='err',h1=[bar]))
        self.assertEqual(len(q['series']['candles'][1]),40)
        self.assertEqual(len(q['series']['daily'][1]),160)
        self.assertNotIn('h1',q['series'])
        self.assertNotIn('secret',json.dumps(q))
        self.assertTrue(dashboard.dual_quote({})['unavailable'])
