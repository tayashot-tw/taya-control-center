"""Counterfactual safety and audit regression tests. Only local fakes."""
import json
import time
from decimal import Decimal as D
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from bigone_client import PAIR,PAIRS
from entry_quality import assess, wait_reason
from order_history import recent_orders
from portfolio import bid_window
from test_r8_execution import bars, iso, trade, NOW
from trade_runner import record_cancel,last_empty_cancel


class NewEvidence(TestCase):
    def check(self,marks,cutoff):
        return assess(PAIR,'99.97','100',2,bars(),marks,NOW,after_cancel=cutoff)

    def test_old_sells_cannot_rearm_empty_bid(self):
        cutoff=NOW-15
        for ago in [15,25,40]:
            decision=self.check([trade(100,ago),trade(100,1,'BID')],cutoff)
            self.assertEqual(decision['status'],'WAIT_FRESH_SELL')
            self.assertIn('零成交',wait_reason(decision))
        self.assertEqual(self.check([trade(100,16),trade(100,2)],cutoff)['status'],'NEAR')
        self.assertEqual(self.check([trade(100,30)],NOW-60)['status'],'NEAR')
        self.assertEqual(self.check([trade(100,30)],None)['status'],'NEAR')

    def test_prefer_inserted_at_and_do_not_mix_pre_cancel_low(self):
        old=dict(trade(100,1),inserted_at=iso(NOW-21))
        self.assertEqual(self.check([old],NOW-20)['status'],'WAIT_FRESH_SELL')
        marks=[old,trade('100.05',10),trade(100,1,'BID')]
        self.assertEqual(self.check(marks,NOW-20)['status'],'TOO_FAR')
        marks.append(dict(trade('100',8),inserted_at=iso(NOW-8)))
        del marks[-1]['created_at']
        self.assertEqual(self.check(marks,NOW-20)['status'],'NEAR')

    def test_zero_fill_memory_is_per_pair_epoch_and_only_for_bids(self):
        state=dict(capital_epoch=1,decision_exchange_start=NOW-5)
        order=dict(side='BID',price='99.97',amount='1',asset_pair_name=PAIR)
        closed=dict(state='CANCELLED',filled_amount='0',is_open=False)
        d={}
        with patch('trade_runner.time.monotonic',return_value=10):
            self.assertTrue(record_cancel(state,d,order,closed,5))
        self.assertEqual(last_empty_cancel(state,PAIR),NOW)
        self.assertIsNone(last_empty_cancel(state,PAIRS[1]))
        self.assertEqual(d['cancel_filled'],'0')
        state['capital_epoch']=2
        self.assertIsNone(last_empty_cancel(state,PAIR))
        self.assertFalse(record_cancel(state,d,order,dict(closed,filled_amount='.2'),5))
        self.assertTrue(record_cancel(state,d,dict(order,side='ASK'),closed,5))
        self.assertIsNone(last_empty_cancel(state,PAIR))
        with self.assertRaises(RuntimeError):record_cancel(state,d,order,dict(closed,is_open=True),5)

    def test_price_intersection_rounds_both_bounds_inward(self):
        params=(D('100'),D('.01'))
        r=bid_window(*params,'99.959','99.901',D('.0002'))
        self.assertEqual(r,dict(fee_bid_max='99.95',reach_bid_min='99.97',window_gap_ticks=2))
        r=bid_window(*params,'99.97','99.901',D('.0002'))
        self.assertEqual(r['window_gap_ticks'],0)
        self.assertIsNone(bid_window(*params,None,'99.9',D('.0002'))['window_gap_ticks'])
        self.assertIsNone(bid_window(*params,'100','99.9',None)['window_gap_ticks'])

    def test_history_exposes_only_verified_amount_and_allowed_cause(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            order=dict(asset_pair_name=PAIR,side='BID',price='99.97',amount='1')
            rows=[dict(pair=PAIR,live=True,time=iso(NOW),order=order,decision={'pending_order_action':'NEW'})]
            d=dict(pending_order_action='CANCEL',cancel_reason='TREND_LOST',
                   cancel_price='99.97',cancel_amount='1',cancel_final_state='CANCELLED',
                   cancel_filled='.25',private='never_show')
            rows.append(dict(pair=PAIR,live=True,time=iso(NOW+20),decision=d))
            rows.extend([rows[0],dict(rows[1],decision=dict(d,cancel_price='98',cancel_reason='never_show'))])
            (root/'events.jsonl').write_text(''.join(json.dumps(x)+'\n' for x in rows),encoding='utf8')
            data=recent_orders(root,True)['rows']
            self.assertEqual(data[2]['filled'],'0.25')
            self.assertEqual(data[2]['reason'],'TREND_LOST')
            self.assertNotIn('filled',data[0])
            self.assertNotIn('never_show',str(data))

    def test_history_cancellation_race_is_not_an_empty_cancellation(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            order=dict(asset_pair_name=PAIR,side='BID',price='99.97',amount='1')
            rows=[]
            for status,amount in [('FILLED','1'),('REJECTED','0'),('FILLED','.2')]:
                rows.append(dict(pair=PAIR,live=True,time=iso(NOW),order=order,decision={'pending_order_action':'NEW'}))
                d=dict(pending_order_action='CANCEL',cancel_price='99.97',cancel_amount='1',
                       cancel_final_state=status,cancel_filled=amount)
                rows.append(dict(pair=PAIR,live=True,time=iso(NOW+20),decision=d))
            (root/'events.jsonl').write_text(''.join(json.dumps(x)+'\n' for x in rows),encoding='utf8')
            data=recent_orders(root,True)['rows']
            self.assertNotIn('final_state',data[0])
            self.assertEqual(data[2]['final_state'],'REJECTED')
            self.assertEqual((data[4]['final_state'],data[4]['filled']),('FILLED','1'))
