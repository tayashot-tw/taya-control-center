"""Offline order book, fee, reach and deadline regression checks."""
from decimal import Decimal as D
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch, Mock
from bigone_client import BigONE, PAIR, PAIRS, MarketDataUnavailable
from test_market_clock import bars, MIDNIGHT
from test_recent_filters import RULES
from test_dual_portfolio import KAS_RULES
import portfolio as pf
import trade_runner as tr


class R6Limits(TestCase):
    def rank(self, *, depth='100', rate='.0001', pull='.005', side='BUY', rules=RULES):
        decision=dict(side=side,limit_offset_bps=45,evidence_confidence=.93,
                      allocation_fraction=.4,trade_constraints={},sizing_strength=.4)
        b,a=(D('.021'),D('.02106')) if rules==KAS_RULES else (D(100),D('100.04'))
        prices=[b*(1+D(rate))**(i-60) for i in range(61)]
        history=[dict(close=str(price),low=str(price*(1-D(pull)))) for price in prices]
        return pf.rank(decision,D(0) if side=='BUY' else D(1),D(24),(b,a,D(depth)),rules,history)

    def test_far_fee_covered_buy_skipped_not_repriced(self):
        row,p,m=self.rank(pull='.0001')
        self.assertTrue(m['outside_pullback'])
        self.assertGreater(m['net_room_pct'],0)
        self.assertFalse(row['eligible'])
        self.assertIsNone(p)
        _,order,meta=self.rank()
        self.assertEqual(m['proposed_price'],order['price'])
        self.assertLessEqual(D(order['price']),D(meta['buy_ceiling']))

    def test_one_bad_wick_cannot_define_the_market(self):
        candles=[dict(close='100',low='99.90') for _ in range(61)]
        candles[32]['low']='25'
        self.assertEqual(pf.pullback_range(candles),D('.001'))
        candles[32]['low']='101'
        with self.assertRaises(MarketDataUnavailable):
            pf.pullback_range(candles)

    def test_size_down_keeps_post_only_amount_fee_and_exit(self):
        r,p,m=self.rank(depth='3.41',rate='.0008',rules=KAS_RULES)
        self.assertTrue(r['eligible'])
        self.assertTrue(m['depth_reduced'])
        self.assertLess(D(p['amount']),D(m['before_depth_amount']))
        self.assertTrue(p['post_only'])
        self.assertFalse(p['immediate_or_cancel'])
        self.assertEqual(p['amount'],m['proposed_amount'])
        total=D(p['amount'])*D(p['price'])
        self.assertLessEqual(total,D('3.41'))
        self.assertEqual(total,D(m['proposed_quote_usdt']))
        self.assertEqual(total*D('.002'),D(m['estimated_entry_fee_usdt']))
        self.assertTrue(pf.resellable(D(0),D(p['amount']),D(p['price']),KAS_RULES))
        self.assertIsNone(self.rank(depth='1.49',rate='.0008',rules=KAS_RULES)[1])
        self.assertIsNone(self.rank(depth='1.51',rate='.0008',rules=KAS_RULES)[1])

    def test_no_buy_on_falling_market_and_no_veto_of_neural_sell(self):
        self.assertIsNone(self.rank(rate='-.0003',depth='5')[1])
        self.assertEqual(self.rank(side='SELL',pull='0',rate='-.0003')[1]['side'],'ASK')

    def test_no_replace_on_late_fill_or_equal_bid(self):
        old={'price':'1.25','side':'BID'}
        self.assertTrue(tr.replacement_hold(old,D(0),{'filled_amount':'.01'},dict(old,price='1.24')))
        self.assertTrue(tr.replacement_hold(old,D(0),{'filled_amount':'0'},dict(old,price='1.250')))
        self.assertFalse(tr.replacement_hold(old,D(0),{'filled_amount':'0'},dict(old,price='1.24')))
        self.assertFalse(tr.replacement_hold(old,D(0),{'filled_amount':'0'},dict(old,side='ASK')))

    def test_review_uses_at_most_one_retry(self):
        wide=(D(40),D(100),D(2))
        normal=(D(100),D('100.1'),D(2))
        with patch.object(pf,'book',side_effect=[wide,normal,wide,wide]) as book:
            self.assertEqual(tr.review_quote(None,PAIR,None),normal)
            self.assertEqual(tr.review_quote(None,PAIR,None),wide)
            self.assertEqual(book.call_count,4)
            with self.assertRaises(tr.DecisionDeadlineExceeded):
                tr.review_quote(None,PAIR,0)
            self.assertEqual(book.call_count,4)

    def test_final_wide_quote_does_not_cancel_pending(self):
        root=Path(self.enterContext(TemporaryDirectory()))
        ledger=tr.Ledger(root,False)
        ledger.initialize(D(3626))
        ledger.enabled=(PAIR,)
        ledger.state['pending']={'payload':{'asset_pair_name':PAIR,'side':'BID','price':'3600','amount':'.001'}}
        engine=tr.MultiEngine.__new__(tr.MultiEngine)
        engine.ledger=ledger
        engine.directory=root
        engine.client=Mock()
        history=bars('MIN1')[::-1]
        engine.client.candles.return_value=history
        engine.client.ticker.return_value=D(3626),D(3628)
        engine.client.rules.return_value=RULES
        engine.books={PAIR:ledger}
        engine.events={PAIR:root/'events-PAXG.jsonl'}
        engine.updates=Mock()
        signal=dict(side='BUY',pair=PAIR,input_bid='3626',input_ask='3628',limit_offset_bps=45,
                    evidence_confidence=.93,allocation_fraction=.4,trade_constraints={},sizing_strength=.4)
        engine.analyze=Mock(return_value=(dict(eligible=True,enabled=True),signal,history))
        with patch.object(pf,'book',return_value=(D(2300),D(3628),D(100))),patch.object(
                tr,'cancel_pending') as cancel, patch('builtins.print'):
            now=tr.time.monotonic()
            self.assertTrue(engine.decide(now,now+20))
            cancel.assert_not_called()
        self.assertEqual(signal['pending_order_action'],'KEEP')
        self.assertTrue(signal['quote_review_skipped'])


class ClosedBars(TestCase):
    def test_cache_only_same_pair_and_completed_higher_timeframe(self):
        api=BigONE()
        api.exchange_time=Mock(return_value=MIDNIGHT+1)
        api.request=Mock(side_effect=lambda path,query:bars(query['period']))
        for p in PAIRS:
            for period in ('DAY1','HOUR1','MIN15','MIN1'):
                api.candles(period,p)[-1]['close']='0'
                self.assertEqual(api.candles(period,p)[-1]['close'],'1')
        self.assertEqual(api.request.call_count,10)
        api.exchange_time.return_value=MIDNIGHT+301
        api.candles('MIN15')
        self.assertEqual(api.request.call_count,11)

    def test_boundary_miss_never_reuses_old_series(self):
        api=BigONE()
        api.exchange_time=Mock(return_value=MIDNIGHT+899)
        api.request=Mock(return_value=bars('MIN15'))
        api.candles('MIN15')
        api.exchange_time.return_value=MIDNIGHT+901
        api.request.side_effect=RuntimeError('offline')
        with self.assertRaises(RuntimeError):
            api.candles('MIN15')
