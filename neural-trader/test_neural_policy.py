import unittest
from bigone_client import D,plan,neural_plan,neural_trade_context,valid_order
from neural_policy import decode_activity,inventory_mode

RULES={'base_scale':4,'quote_scale':4,'min_quote_value':'2','max_quote_value':'500000'}


class NeuralSizingChecks(unittest.TestCase):
    def test_single_spike_uses_quarter_of_tradable_range_with_fresh_rounding(self):
        base,cash,bid,ask=map(D,('5.08634360','14.53410983866','1.455','1.465'))
        rules={**RULES,'maker_fee_rate':'0.002','taker_fee_rate':'0.002'}
        bounds=neural_trade_context(base,cash,bid,ask,rules)
        for left,right in ((0,1/.3),(1/.3,0)):
            decision=decode_activity(left,right,1,trade_constraints=bounds)
            payload,details=neural_plan(decision,base,cash,bid,ask,rules)
            lo=D(details['sizing_bounds']['minimum_amount'])
            hi=D(details['sizing_bounds']['maximum_amount'])
            expected=lo+(hi-lo)/4
            self.assertTrue(0<=expected-D(payload['amount'])<D('.0001'))
            self.assertTrue(payload['post_only'])

    def test_fee_cost_and_round_trip_breakeven(self):
        rules={**RULES,'maker_fee_rate':'0.002','taker_fee_rate':'0.003','fee_source':'test'}
        context=neural_trade_context(D(13),D(100),D('1.6'),D('1.61'),rules)
        self.assertGreater(D(context['round_trip_fee_rate']),D('.004'))
        decision=decode_activity(10,30,3,trade_constraints=context)
        payload,meta=neural_plan(decision,D(13),D(100),D('1.6'),D('1.61'),rules)
        value=D(payload['price'])*D(payload['amount'])
        self.assertEqual(D(meta['estimated_entry_fee_usdt']),value*D('.002'))
        self.assertEqual(D(meta['breakeven_exit_price']),D(payload['price'])/D('.998')**2)
        decision=decode_activity(30,10,3,trade_constraints=context)
        payload,meta=neural_plan(decision,D(13),D(100),D('1.6'),D('1.61'),rules)
        self.assertEqual(D(meta['breakeven_exit_price']),D(payload['price'])*D('.998')**2)

    def test_minimum_aware_weak_activity_produces_valid_partial_order(self):
        for left,right,base,cash in ((54,50,D(13),D(0)),(50,54,D(0),D(10))):
            context=neural_trade_context(base,cash,D('1.6'),D('1.61'),RULES)
            decision=decode_activity(left,right,3,trade_constraints=context)
            payload,meta=neural_plan(decision,base,cash,D('1.6'),D('1.61'),RULES)
            self.assertIsNotNone(payload)
            value=D(payload['amount'])*D(payload['price'])
            self.assertGreaterEqual(value,D(2))
            if decision['side']=='BUY':
                self.assertLessEqual(value*D('1.01'),cash*D('.5'))
            else:
                self.assertLessEqual(D(payload['amount'])*D('1.01'),base*D('.5'))

    def test_minimum_cannot_override_half_position_or_gate(self):
        context=neural_trade_context(D(1),D(0),D('1.6'),D('1.61'),RULES)
        decision=decode_activity(100,0,3,trade_constraints=context)
        self.assertEqual(decision['side'],'HOLD')
        self.assertEqual(decision['minimum_order_veto'],'NO_FEASIBLE_PARTIAL_ORDER')
        context=neural_trade_context(D(13),D(0),D('1.6'),D('1.61'),RULES)
        self.assertEqual(decode_activity(100,0,0,trade_constraints=context)['side'],'HOLD')

    def test_fresh_balance_cannot_force_an_unaffordable_minimum(self):
        context=neural_trade_context(D(13),D(0),D('1.6'),D('1.61'),RULES)
        decision=decode_activity(100,0,3,trade_constraints=context)
        payload,meta=neural_plan(decision,D(1),D(0),D('1.6'),D('1.61'),RULES)
        self.assertIsNone(payload)
        self.assertEqual(meta['minimum_order_veto'],'NO_FEASIBLE_PARTIAL_ORDER')

    def test_lot_rounding_and_optional_minimum_quantity(self):
        rules={**RULES,'min_base_amount':'1.30005'}
        context=neural_trade_context(D(13),D(0),D('1.6'),D('1.61'),rules)
        self.assertEqual(context['SELL']['minimum_amount'],'1.3001')
        decision=decode_activity(54,50,3,trade_constraints=context)
        payload,_=neural_plan(decision,D(13),D(0),D('1.6'),D('1.61'),rules)
        self.assertGreaterEqual(D(payload['amount']),D('1.3001'))
        self.assertIsNone(valid_order({**payload,'amount':'1.3'},rules))

    def test_inventory_modes(self):
        self.assertEqual(inventory_mode(D(0),D(0)),'STOP')
        self.assertEqual(inventory_mode(D(13),D(0)),'SELL_OR_HOLD')
        self.assertEqual(inventory_mode(D(0),D(10)),'BUY_SELL_HOLD')

    def test_order_planner_vetoes_buy_when_cash_is_zero(self):
        decision=decode_activity(10,30,3)
        payload,metadata=neural_plan(decision,D(13),D(0),D('1.6'),D('1.61'),RULES)
        self.assertIsNone(payload)
        self.assertEqual(metadata['balance_veto'],'SELL_OR_HOLD')
    def order(self,decision,base=D(13),cash=D(0)):
        return plan(decision['side'],base,cash,D('1.6'),D('1.61'),RULES,
            max_order_usdt=D(RULES['max_quote_value']),allocation_fraction=decision['allocation_fraction'])

    def test_cashless_first_order_is_partial_sell_and_preserves_raw_readout(self):
        decision=decode_activity(10,30,3,sell_only=True)
        self.assertEqual(decision['raw_side'],'BUY')
        self.assertEqual(decision['side'],'SELL')
        self.assertTrue(decision['constraint_applied'])
        payload=self.order(decision)
        self.assertEqual(payload['side'],'ASK')
        self.assertGreater(D(payload['amount']),0)
        self.assertLess(D(payload['amount']),D('13'))

    def test_no_gate_waits_instead_of_fabricating_first_order(self):
        decision=decode_activity(10,30,0,sell_only=True)
        self.assertEqual(decision['side'],'HOLD')
        self.assertIsNone(self.order(decision))

    def test_strength_changes_fraction(self):
        weak=decode_activity(40,60,3)
        strong=decode_activity(20,80,3)
        self.assertLess(weak['allocation_fraction'],strong['allocation_fraction'])
        self.assertLess(D(self.order(weak,cash=D(100))['amount']),
                        D(self.order(strong,cash=D(100))['amount']))

    def test_both_sides_use_balance_without_half_ceiling(self):
        self.assertGreater(decode_activity(0,100,3)['allocation_fraction'],.5)
        self.assertGreater(decode_activity(100,0,3)['allocation_fraction'],.5)
        for left,right in ((0,100),(100,0),(20,80),(70,30)):
            decision=decode_activity(left,right,3)
            payload=self.order(decision,cash=D(100))
            self.assertLessEqual(decision['allocation_fraction'],1.)
            if payload['side']=='BID':
                self.assertLess(D(payload['amount'])*D(payload['price']),D(100))
            else:
                self.assertLess(D(payload['amount']),D('13'))

    def test_tiny_neural_amount_does_not_get_rounded_up(self):
        decision=decode_activity(52,48,3,sell_only=True)
        self.assertIsNone(self.order(decision))

    def test_invalid_allocation_is_rejected(self):
        for value in ('1.01','-0.1','NaN'):
            with self.assertRaises(ValueError):
                plan('SELL',D(13),D(0),D('1.6'),D('1.61'),RULES,
                     allocation_fraction=value)

    def test_neural_limit_is_passive_and_varies_with_activity(self):
        weak=decode_activity(20,40,3)
        strong=decode_activity(0,100,3)
        a,metadata=neural_plan(weak,D(13),D(100),D('1.6'),D('1.61'),RULES)
        b,_=neural_plan(strong,D(13),D(100),D('1.6'),D('1.61'),RULES)
        self.assertLess(D(a['price']),D(b['price']))
        self.assertLessEqual(D(b['price']),D('1.6'))
        self.assertTrue(a['post_only'])
        self.assertFalse(a['immediate_or_cancel'])
        self.assertEqual(metadata['order_lifetime'],'UNTIL_NEXT_DECISION')

    def test_neural_sell_preserves_minimum_price_and_partial_amount(self):
        decision=decode_activity(10,30,3,sell_only=True)
        payload,_=neural_plan(decision,D(13),D(0),D('1.6'),D('1.61'),RULES)
        self.assertEqual(payload['side'],'ASK')
        self.assertGreaterEqual(D(payload['price']),D('1.61'))
        self.assertLess(D(payload['amount']),D('13'))

    def test_small_proposal_remains_visible_but_is_not_sent(self):
        decision=decode_activity(50,54,3,sell_only=True)
        payload,metadata=neural_plan(decision,D(13),D(0),D('1.6'),D('1.61'),RULES)
        self.assertIsNone(payload)
        self.assertGreater(D(metadata['proposed_amount']),0)
        self.assertLess(D(metadata['proposed_quote_usdt']),2)


if __name__=='__main__':
    unittest.main()
