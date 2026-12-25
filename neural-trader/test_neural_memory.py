import unittest
import torch
from gpu_fly import outcome_weights
from neural_policy import decode_activity
from analyze_trades import summarize


class MemoryChecks(unittest.TestCase):
    def test_sparse_one_sided_spike_is_not_maximal_size_evidence(self):
        sparse=decode_activity(0,1/.3,1)
        sustained=decode_activity(0,100,1)
        self.assertAlmostEqual(sparse['sizing_strength'],.25)
        self.assertGreater(sustained['sizing_strength'],.9)
        self.assertGreater(sustained['allocation_fraction'],sparse['allocation_fraction'])
        self.assertEqual(sparse['side'],sustained['side'])
        self.assertEqual(sparse['limit_offset_bps'],sustained['limit_offset_bps'])
        self.assertGreater(decode_activity(0,1e8,1)['sizing_strength'],.99999)
        self.assertAlmostEqual(decode_activity(0,10,1,observation_seconds=.1)['sizing_strength'],.25)

    def test_outcome_changes_only_previous_active_compartment(self):
        w=torch.ones(4);baseline=w.clone()
        prior=torch.tensor([10.,0.,10.,0.]);compartment=torch.tensor([True,True,False,False])
        result=outcome_weights(w,baseline,prior,1.,torch.tensor(5.),compartment)
        self.assertLess(result[0],w[0])
        torch.testing.assert_close(result[1:],w[1:])

    def test_first_observation_and_neutral_reward_do_not_invent_memory(self):
        w=torch.ones(4);mask=torch.ones(4,dtype=torch.bool)
        for trace,reward in ((torch.zeros(4),1.),(torch.ones(4)*10,0.)):
            torch.testing.assert_close(outcome_weights(w,w,trace,reward,torch.tensor(50.),mask),w)

    def test_memory_remains_bounded(self):
        w=torch.ones(4);prior=torch.full((4,),100000.)
        result=outcome_weights(w,w,prior,-1.,torch.tensor(100.),torch.ones(4,dtype=torch.bool))
        torch.testing.assert_close(result,w*.1)

    def test_silence_is_explicit_hold_never_a_forced_trade(self):
        for args,reason in [((0,0,5),'MOTOR_SILENT'),((10,30,0),'GATE_SILENT'),((10,10.5,3),'WEAK_RATE_DIFFERENCE')]:
            result=decode_activity(*args)
            self.assertEqual(result['side'],'HOLD');self.assertEqual(result['hold_reason'],reason)
        self.assertIsNone(decode_activity(10,30,3)['hold_reason'])

    def test_audit_does_not_count_submitted_orders_as_fills(self):
        rows=[{'time':str(i),'decision':{'side':'HOLD','left_hz':0,'right_hz':0,'gate_spikes':0},
               'order':{'side':'ASK'},'base':'10','cash':'0','equity_usdt':str(20-i)} for i in range(3)]
        report=summarize(rows)
        self.assertEqual(report['submitted_order_events'],3)
        self.assertEqual(report['inventory_change_intervals'],0)
        self.assertEqual(report['marked_pnl_usdt'],'-2')


if __name__=='__main__':unittest.main()
