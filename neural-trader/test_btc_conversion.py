"""All exchange mutations here are local mocks."""
import json
import tempfile
from unittest import TestCase
from unittest.mock import Mock, patch
from pathlib import Path
from bigone_client import BigONE,D,PAIR,SOURCE_PAIR,TransientNetworkError,neural_plan
from trade_runner import Ledger,convert_pearl,settle_conversion,execute,check_account,Lock
import capital


def balances(pearl='2.012345',usd='21.15',paxg='.03'):
    return {k:{'total':D(v),'free':D(v)} for k,v in [('PAXG',paxg),('USDT',usd),('PEARL',pearl)]}


class ConversionTests(TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.path=self.root/'bigone-dual-live'
        self.path.mkdir()
        self.old=self.root/'bigone-live'/'state.json'
        self.old.parent.mkdir()
        self.old.write_text(json.dumps({'live':True,'base':'1','cash':'21.15','key_fingerprint':'test',
            'expected_account':{'USDT':'21.15','PEARL':'1'}}))
        self.pre=balances()
        req=capital.initial_request(self.path,'test',self.pre,None)
        self.ledger=Ledger(self.path,True)
        self.ledger.initialize(D('46370'),self.pre,'test',req)
        self.ledger.state.update(reward_reference_equity='21.15',peak_equity='21.15')
        self.api=Mock()
        self.api.trading_fees.return_value={'taker_fee_rate':'.002'}
        self.api.rules.return_value={'name':SOURCE_PAIR,'base_scale':4,'quote_scale':4,
                                    'min_quote_value':'2','max_quote_value':'500000'}
        self.api.ticker.side_effect=lambda pair=PAIR:(D('1.5'),D('1.51')) if pair==SOURCE_PAIR else (D('46370'),D('46371'))
        self.api.balances.side_effect=[self.pre,balances('1.012345','22.647')]
        self.api.lookup.side_effect=self.lookup

    def lookup(self,cid):
        p=Ledger(self.path,True).state['conversion_pending']['payload']
        self.assertEqual(cid,p['client_order_id'])
        return {**p,'id':'1','filled_amount':'1','avg_deal_price':'1.5','state':'CANCELLED'}

    def test_handoff_and_partial_conversion(self):
        old=self.old.read_bytes()
        self.assertEqual(self.ledger.inventory(),(D(0),D('21.15')))
        self.assertTrue(convert_pearl(self.api,self.ledger,self.pre))
        payload=self.api.create.call_args.args[0]
        self.assertEqual((payload['asset_pair_name'],payload['side'],payload['amount'],payload['price']),
                         ('PEARL-USDT','ASK','2.0123','1.5000'))
        self.assertTrue(payload['immediate_or_cancel'])
        reopened=Ledger(self.path,True)
        self.assertFalse(settle_conversion(self.api,reopened))
        self.assertEqual(reopened.inventory(),(D(0),D('22.647')))
        for k in ['capital_basis_usdt','reward_reference_equity','peak_equity','last_equity']:
            self.assertEqual(D(reopened.state[k]),D('22.647'))
        self.assertEqual(reopened.state['capital_epoch'],2)
        self.assertNotIn('unscored_fills',reopened.state)
        self.assertEqual(old,self.old.read_bytes())
        self.api.create.assert_called_once()

    def test_pending_or_small_or_stopped(self):
        self.assertFalse(convert_pearl(self.api,self.ledger,balances('.01')))
        self.ledger.state['pending']={'side':'BID'}
        self.assertFalse(convert_pearl(self.api,self.ledger,self.pre))
        self.ledger.state['pending']=None
        (self.path/'STOP').touch()
        self.assertFalse(convert_pearl(self.api,self.ledger,self.pre))
        self.api.create.assert_not_called()

    def test_timeout_recovery_reads_only(self):
        self.api.create.side_effect=TransientNetworkError('timeout')
        self.assertTrue(convert_pearl(self.api,self.ledger,self.pre))
        self.api.create.assert_called_once()

    @patch('trade_runner.time.sleep')
    def test_ambiguous_extra_usdt_cannot_be_capital_or_replayed(self,_):
        self.api.balances.side_effect=[self.pre]+[balances('1.012345','23.647')]*6
        with self.assertRaises(RuntimeError):
            convert_pearl(self.api,self.ledger,self.pre)
        ledger=Ledger(self.path,True)
        self.assertFalse(convert_pearl(self.api,ledger,self.pre))
        with self.assertRaises(RuntimeError):
            execute(self.api,ledger,{'asset_pair_name':PAIR,'side':'BID'})
        self.assertEqual(ledger.inventory(),(D(0),D('21.15')))
        self.api.create.assert_called_once()

    def test_foreign_order_and_source_buy_are_rejected(self):
        with patch.object(BigONE,'request') as req:
            for pair,side in [(SOURCE_PAIR,'BID'),('ETH-USDT','ASK')]:
                with self.assertRaises(ValueError):
                    BigONE().create(dict(asset_pair_name=pair,side=side,type='LIMIT',immediate_or_cancel=True))
            req.assert_not_called()
        self.api.lookup.side_effect=lambda cid:{**self.lookup(cid),'side':'BID'}
        with self.assertRaises(RuntimeError):
            convert_pearl(self.api,self.ledger,self.pre)
        self.assertIsNotNone(Ledger(self.path,True).state['conversion_pending'])

    def test_no_silent_admission_of_other_funds(self):
        for data in [balances(usd='31'),balances(paxg='.04'),balances(pearl='.02')]:
            with self.assertRaises(RuntimeError):check_account(self.ledger.state,data,self.ledger)
        check_account(self.ledger.state,balances(pearl='5'),self.ledger)
        self.assertEqual(self.ledger.inventory(),(D(0),D('21.15')))
        with self.assertRaises(ValueError):capital.initial_request(self.path,'wrong',self.pre,None)
        old=json.loads(self.old.read_text())
        self.old.write_text(json.dumps({**old,'pending':{'side':'ASK'}}))
        with self.assertRaises(ValueError):capital.initial_request(self.path,'test',self.pre,None)

    def test_paxg_lot_and_minimum(self):
        rules={'base_scale':4,'quote_scale':2,'min_quote_value':'1','max_quote_value':'1000000'}
        d={'side':'BUY','allocation_fraction':'.3','limit_offset_bps':'10','sizing_strength':'.3','trade_constraints':{}}
        order,_=neural_plan(d,D(0),D('21.15'),D(3662),D(3663),rules)
        self.assertEqual(order['asset_pair_name'],'PAXG-USDT')
        self.assertEqual(D(order['amount']).as_tuple().exponent,-4)
        value=D(order['amount'])*D(order['price'])
        self.assertTrue(1<=value<D('21.15'))
        self.assertIsNone(neural_plan(d,D(0),D('.99'),D(3662),D(3663),rules)[0])
