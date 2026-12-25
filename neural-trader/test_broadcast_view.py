import json
import unittest
from broadcast_view import project


class BroadcastPrivacyChecks(unittest.TestCase):
    def test_private_fields_never_reach_public_projection(self):
        secret='SECRET_SENTINEL_prl1_wallet_API_192.0.2.20'
        data={'mode':'live','server_time':100,'state':{'base':secret,'cash':secret,
            'last_execution_note':secret,'last_decision':{'side':'BUY','gpu':secret,
            'planned_amount':secret,'reward_signal':{'kind':'REWARD','value':.5,'delta_usdt':secret}}},
            'runtime':{'phase':'waiting','detail':secret,'pid':123,'time':99},
            'market':{'candles':[{'close':'1.6','secret':secret}],'error':secret},
            'mining':{'address':secret},'events':[{'order':secret}],
            'neural_activity':{'source':'measured_gpu_lif','session':secret,'frames':[
                {'groups_hz':{'KC':20,'secret':secret},'sample_counts':[1,0],
                 'sample_indices':secret,'observed_at':99,'secret':secret}]}}
        result=project(data)
        self.assertNotIn(secret,json.dumps(result))
        self.assertEqual(result['side'],'BUY')
        self.assertEqual(result['reward_strength'],.5)
        self.assertEqual(result['activity'][0]['groups_hz']['KC'],20)

    def test_invalid_strings_cannot_be_displayed_as_status_or_neural_data(self):
        result=project({'state':{'last_decision':{'side':'SECRET','left_hz':'NaN'}},
                        'runtime':{'phase':'SECRET'}})
        self.assertIsNone(result['side'])
        self.assertIsNone(result['left_hz'])
        self.assertEqual(result['phase'],'unknown')
