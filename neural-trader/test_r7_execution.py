"""Offline regression tests for dual-market decision and streaming changes."""
import json
from datetime import datetime, timezone
from decimal import Decimal as D
from unittest import TestCase
from unittest.mock import Mock

from bigone_client import BigONE, PAIR, PAIRS
from broadcast_view import project
from decision_context import minute_bid_range
from external_markets import ExternalMarkets
from portfolio import rank
from test_recent_filters import RULES
from trade_runner import pending_policy


class BatchTests(TestCase):
    def test_exact_pair_match_fresh_each_cycle(self):
        c=BigONE()
        fees=[dict(asset_pair_name=p, maker_fee_rate=str(i/1000),taker_fee_rate='0.002')
              for i,p in enumerate(PAIRS)]
        rules=[dict(name=p,quote_scale=i) for i,p in enumerate(PAIRS)]
        c.request=Mock(side_effect=[rules[::-1], fees[::-1], list(rules), [fees[0]], [fees[1]]])
        for _ in range(2):
            spec=c.rules_for(PAIRS)
            rates=c.fees_for(PAIRS)
            self.assertEqual(list(spec),list(PAIRS))
            self.assertEqual(spec[PAIR]['quote_scale'],0)
            self.assertEqual(D(rates[PAIRS[1]]['maker_fee_rate']),D('.001'))
        self.assertEqual(c.request.call_count,5)
        self.assertEqual(c.request.call_args_list[1].kwargs,
                         {'private':True,'query':{'asset_pair_names':'PAXG-USDT,KAS-USDT'}})
        self.assertEqual(c.request.call_args.kwargs['query']['asset_pair_names'],'KAS-USDT')

    def test_missing_duplicate_and_nonfinite_fail_closed(self):
        c=BigONE()
        fee=dict(asset_pair_name=PAIR,maker_fee_rate='.002',taker_fee_rate='.002')
        c.request=Mock(return_value=[fee])
        with self.assertRaises(RuntimeError): c.fees_for(PAIRS)
        c.request.return_value=[fee,fee]
        with self.assertRaises(RuntimeError): c.fees_for(PAIRS)
        c.request.return_value=[dict(fee,maker_fee_rate='NaN')]
        with self.assertRaises(ValueError): c.trading_fees()
        c.request.return_value=[dict(name=PAIR),dict(name=PAIR)]
        with self.assertRaises(RuntimeError): c.rules_for(PAIRS)

    def test_reference_candles_by_symbol_and_close_boundary(self):
        for period,step in [('15m',900),('1h',3600),('1d',86400)]:
            rows=[[i*step*1000,0,0,0,str(100+i) if i<11 else '9999',0,
                   (i+1)*step*1000-1] for i in range(12)]
            get=Mock(return_value=rows)
            a=ExternalMarkets(fetch=get,pair=PAIR)
            self.assertEqual(a.venues,('Binance','LBank'))
            t=a._read('Binance',period,step*11+5)
            self.assertAlmostEqual(t['return_1'],110/109-1)
            self.assertIn('symbol=PAXGUSDT&interval='+period,get.call_args.args[0])
            rows[4][6]+=1
            with self.assertRaises(ValueError): a._read('Binance',period,step*11+5)
            b=ExternalMarkets(fetch=get,pair=PAIRS[1])
            self.assertEqual(b.venues,('MEXC','LBank'))
            with self.assertRaises(ValueError): b._read('Binance',period,step*11+5)


class ShortRangeTests(TestCase):
    def rows(self):
        return [dict(pair=PAIR, capital_epoch=2,
                     time=datetime.fromtimestamp(10000+i*20+8,timezone.utc).isoformat(),
                     decision=dict(decision_slot=10000+i*20),
                     mark_bid='100' if i%2==0 else '99.9', mark_ask='100.1')
                for i in range(27)]

    def test_needs_completed_windows_in_one_epoch(self):
        rows=self.rows()
        self.assertEqual(minute_bid_range(rows,PAIR,2,10540),{'samples':24,'p90':'0.001'})
        self.assertFalse(minute_bid_range(rows,PAIR,2,10526))
        self.assertFalse(minute_bid_range(rows,PAIR,2,10600))
        self.assertFalse(minute_bid_range(rows,PAIRS[1],2,10540))
        self.assertFalse(minute_bid_range(rows,PAIR,3,10540))
        for override in [dict(mark_bid='NaN'),dict(mark_ask='110'),dict(pair=PAIRS[1]),
                         dict(capital_epoch=3),dict(decision=dict(decision_slot=10200,skipped=True)),
                         dict(time='bad'),dict(decision=dict(decision_slot=10220))]:
            rows=self.rows()
            rows[10].update(override)
            self.assertEqual(minute_bid_range(rows,PAIR,2,10540),{})

    def test_far_entry_only_never_raise_limit_or_block_exit(self):
        def candidate(drop, side='BUY'):
            d=dict(side=side,limit_offset_bps=45,evidence_confidence=.93,
                   allocation_fraction=.4,trade_constraints={},sizing_strength=.4,
                   recent_execution_context={'minute_bid_range':drop})
            closes=[D(100)*D('1.0001')**(i-60) for i in range(61)]
            return rank(d,D(1),D(24),(D(100),D('100.04'),D(100)),RULES,
                        [dict(close=str(p),low=str(p*D('.992'))) for p in closes])
        old=candidate({})
        near=candidate(dict(samples=24,p90='.005'))
        far=candidate(dict(samples=24,p90='.0005'))
        self.assertIsNotNone(old[1])
        self.assertEqual(old[1],near[1])
        self.assertIsNone(far[1])
        self.assertTrue(far[2]['outside_minute'])
        self.assertFalse(far[2]['outside_pullback'])
        self.assertEqual(far[2]['proposed_price'],old[1]['price'])
        self.assertEqual(candidate(dict(samples=24,p90='0'),'SELL')[1]['side'],'ASK')
        self.assertEqual(candidate(dict(samples=23,p90='0'))[1],old[1])
        d=dict(far[2],side='BUY')
        self.assertEqual(pending_policy({'payload':old[1]},d,None,2),'KEEP')
        d['buy_ceiling']='1'
        self.assertEqual(pending_policy({'payload':old[1]},d,None,2),'CANCEL')
        self.assertEqual(d['cancel_reason'],'ABOVE_NET_CEILING')


class ProjectionTests(TestCase):
    def test_activity_separate_from_selected_pair_and_no_secrets(self):
        marker='SECRET_SENTINEL'
        data=dict(mode='live',state=dict(live=True,cash='24.5',last_decision=dict(pair=PAIR)),
                  dual=dict(focus=PAIR,interval=20,positions={'PAXG':marker,'KAS':'10'},
                            rows={PAIR:dict(action=marker),PAIRS[1]:dict(action='BUY')},
                            quotes={PAIR:dict(time=120,bid='100',ask='101',
                                              series=dict(candles=[marker,[1,2,marker]]))}),
                  neural_activity=dict(source='measured_gpu_lif',
                                       frames=[dict(pair=PAIRS[1],observed_at=120,secret=marker)]))
        result=project(data)
        self.assertNotIn(marker,json.dumps(result))
        self.assertEqual(result['activity'][0]['asset'],'KAS')
        self.assertEqual(result['decision_asset'],'PAXG')
        self.assertEqual(result['portfolio']['cash'],24.5)
        self.assertEqual(result['portfolio']['markets']['KAS']['amount'],10)
        self.assertEqual(result['portfolio']['markets']['PAXG']['bars'],[1,2,None])
        data['state']['pending']=True
        data['dual']['order_pair']='KAS-USDT'
        p=project(data)['portfolio']
        self.assertTrue(p['markets']['KAS']['pending'])
        self.assertFalse(p['markets']['PAXG']['pending'])
        data['state']['live']=False
        self.assertIsNone(project(data)['portfolio'])
