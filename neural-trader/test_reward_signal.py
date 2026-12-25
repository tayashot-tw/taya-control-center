import unittest
from decimal import Decimal
from reward_signal import reward_signal


class RewardChecks(unittest.TestCase):
    def test_gain_and_loss_have_opposite_sign_and_bounded_strength(self):
        for equity,kind,sign in [('100.5','REWARD',1),('99.5','PUNISHMENT',-1)]:
            result=reward_signal(equity,'100')
            self.assertEqual(result['kind'],kind)
            self.assertEqual(result['value'],.5*sign)
        self.assertEqual(reward_signal('200','100')['value'],1)
        self.assertEqual(reward_signal('1','100')['value'],-1)

    def test_first_observation_and_noise_are_neutral(self):
        self.assertTrue(reward_signal('20',None)['baseline_reset'])
        self.assertEqual(reward_signal('20',None)['value'],0)
        self.assertEqual(reward_signal('100.0001','100')['kind'],'NEUTRAL')
        self.assertEqual(reward_signal('100','100')['value'],0)

    def test_fees_can_turn_a_gross_gain_into_punishment(self):
        gross=Decimal('100.1')
        net=gross*(1-Decimal('.002'))
        self.assertEqual(reward_signal(gross,'100')['kind'],'REWARD')
        self.assertEqual(reward_signal(net,'100')['kind'],'PUNISHMENT')

    def test_invalid_monetary_input_fails_closed(self):
        for equity,reference in [('NaN','100'),('100','0'),('100','Infinity')]:
            with self.assertRaises(ValueError):reward_signal(equity,reference)
