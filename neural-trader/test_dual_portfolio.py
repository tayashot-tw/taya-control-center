"""Paper and mock order tests for the dual strategy. No private connections."""
import json
import tempfile
from pathlib import Path
from unittest import TestCase
from unittest.mock import Mock,patch
import portfolio as pf
import capital,dashboard
from bigone_client import D, BigONE,PAIR,PAIRS
from trade_runner import Ledger,reconcile,execute,paper_fill,halt_if_empty,check_account

KAS='KAS-USDT'
KAS_RULES=dict(name=KAS,base_scale=2,quote_scale=5,min_quote_value='1.5',max_quote_value='1000000',
               maker_fee_rate='.002',taker_fee_rate='.002')

def account(kas='0',usdt='12',paxg='.002'):
    return {k:{'total':D(v),'free':D(v)} for k,v in
        [('KAS',kas),('USDT',usdt),('PAXG',paxg),('PEARL','.8')]}


class PortfolioTest(TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.folder=self.root/'runs'/'bigone-dual-live'
        self.folder.mkdir(parents=True)
        self.ledger=Ledger(self.folder,True)
        self.ledger.initialize(D(3600),account(),'fake',{'id':'a','PAXG':'.002','USDT':'12'})

    def test_no_btc_read_or_submission(self):
        self.assertEqual(PAIRS,('PAXG-USDT','KAS-USDT'))
        api=BigONE()
        with patch.object(api,'request') as req:
            for side in ['ASK','BID']:
                with self.assertRaises(ValueError):api.create({'type':'LIMIT','asset_pair_name':'BTC-USDT','side':side})
            with self.assertRaises(ValueError):api.candles(pair='BTC-USDT')
            req.assert_not_called()
            req.return_value=[{'asset_symbol':'BTC','balance':'0.000271456','locked_balance':'0'}]
            self.assertNotIn('BTC',api.balances())

    def test_manual_sale_is_not_profit_or_silent_allocation(self):
        old=self.folder.parent/'bigone-btc-live'
        old.mkdir()
        before=json.dumps(dict(key_fingerprint='fake',cash='8.62',live=True,
            expected_account={'BTC':'.000271456','USDT':'8.62','PEARL':'.8'}))
        (old/'state.json').write_text(before)
        a=account(usdt='21.08')
        req=capital.initial_request(self.folder,'fake',a,None)
        self.assertEqual(D(req['USDT']),D('8.62'))
        req=capital.initial_request(self.folder,'fake',a,dict(id='top',USDT='12.46',PAXG='0'))
        self.assertEqual(D(req['USDT']),D('21.08'))
        capital.validate_allocation(None,req,a)
        self.assertEqual((old/'state.json').read_text(),before)
        with self.assertRaises(ValueError):capital.initial_request(self.folder,'fake',account(usdt='8'),None)

    def test_dual_partial_then_terminal_and_independent_credit(self):
        l=self.ledger
        l.state['reward_reference_equity']='19.2'
        api=Mock()
        api.balances.side_effect=[account(),account('99.8','10'),account('99.8','10'),account('199.6','8')]
        payload=dict(asset_pair_name=KAS,side='BID',type='LIMIT',amount='200',price='.02',post_only=True)
        def order(cid):
            last=api.lookup.call_count==3
            return {**l.state['pending']['payload'],'filled_amount':'200' if last else '100',
                    'state':'FILLED' if last else 'PENDING','id':'7'}
        api.lookup.side_effect=order
        execute(api,l,payload,rules=KAS_RULES,observation_cursor=42)
        self.assertEqual(l.inventory(KAS),(D('99.8'),D('10')))
        reconcile(api,l,False)
        self.assertEqual(l.inventory(KAS),(D('99.8'),D('10')))
        reconcile(api,l,False)
        self.assertEqual(l.inventory(KAS),(D('199.6'),D('8')))
        self.assertEqual(l.inventory(),(D('.002'),D('8')))
        self.assertEqual(len(l.state['tracks'][KAS]['unscored_fills']),2)
        self.assertNotIn('unscored_fills',l.state)
        self.assertEqual(pf.value(l.state,{PAIR:3600,KAS:'.02'}),D('19.192'))
        self.assertFalse(l.state['pending'])
        api.create.assert_called_once()
        with self.assertRaises(RuntimeError):check_account(l.state,account('198','8'),l)

    def test_only_kas_is_not_empty_or_below_minimum(self):
        l=self.ledger
        l.state.update(base='0',cash='0',positions={'KAS':'100'})
        l.bids[KAS]=D('.02')
        l.minimums={PAIR:D('1'),KAS:D('1.5')}
        self.assertFalse(halt_if_empty(l))
        self.assertIsNone(l.stop_reason(D(3600),D(1)))
        with self.assertRaises(KeyError):pf.value(l.state,{PAIR:3600})

    def test_live_dashboard_all_positions_but_no_account_data(self):
        l=self.ledger
        l.state.update(positions={'KAS':'100'},focus=KAS,comparison={KAS:{'side':'HOLD','secret':'private'}})
        l.save()
        with patch.object(dashboard,'ROOT',self.root),patch.dict(dashboard.CACHE,ticker={'bid':'3600'}),patch.dict(dashboard.KAS_CACHE,ticker={'bid':'.02'}):
            snap=dashboard.snapshot('live')
            self.assertEqual(snap['state']['base'],'100')
            self.assertEqual(D(snap['state']['estimated_equity']),D('21.2'))
            self.assertNotIn('private',json.dumps(snap))
            self.assertNotIn('key_fingerprint',json.dumps(snap))
            self.assertEqual(snap['market']['ticker']['dual']['positions']['PAXG'],'0.002')
            dashboard.KAS_CACHE['error']='stale'
            self.assertNotIn('estimated_equity',dashboard.snapshot('live')['state'])

    def test_spread_depth_and_fee_veto(self):
        d=dict(side='BUY',limit_offset_bps=10,allocation_fraction=.4,trade_constraints={},
               sizing_strength=.4,evidence_confidence=.9)
        bars=[{'close':str(1+i*.005)} for i in range(61)]
        def result(ask,depth,history=bars):
            return pf.rank(d,D(0),D(10),(D('.02'),D(ask),D(depth)),KAS_RULES,history)
        self.assertTrue(result('.02002',100)[0]['eligible'])
        self.assertFalse(result('.021',100)[0]['eligible'])
        self.assertFalse(result('.02002',1)[0]['eligible'])
        self.assertFalse(result('.02002',100,[bars[0]]*61)[0]['eligible'])

    def test_no_switch_while_pending_and_cooldown_does_not_prevent_sell(self):
        rows={PAIR:dict(enabled=True,eligible=True,side='BUY',edge_pct=.1),
              KAS:dict(enabled=True,eligible=True,side='BUY',edge_pct=.3)}
        self.assertEqual(pf.choose(rows,None,None,0,0),KAS)
        self.assertEqual(pf.choose(rows,{'payload':{'asset_pair_name':PAIR}},None,0,0),PAIR)
        self.assertEqual(pf.choose(rows,None,PAIR,0,299),PAIR)
        rows[KAS]['side']='SELL'
        self.assertEqual(pf.choose(rows,None,PAIR,0,299),KAS)
