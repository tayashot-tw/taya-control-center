import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from neural_activity import ActivityPublisher,read_activity
import torch
import numpy as np
from gpu_fly import GPUFly


class ActivityChecks(unittest.TestCase):
    @unittest.skipUnless(torch.cuda.is_available(),'CUDA required')
    def test_gpu_frames_account_for_actual_spikes_on_small_kernel_fixture(self):
        # Exercise the real GPU step loop without loading the full graph or any trading runner.
        brain=GPUFly.__new__(GPUFly)
        n=8
        brain.steps=100
        brain.ids=np.arange(n)
        index=lambda *items:torch.tensor(items,device='cuda',dtype=torch.long)
        brain.retina=index(0,1);brain.uv=np.array([[0,0],[1,1]])
        brain.lamina=index(2);brain.kc=index(3)
        brain.left=index(4);brain.right=index(5);brain.gate=index(6)
        brain.reward=index(7);brain.aversive=index(6)
        brain.activity_groups={'KC':brain.kc,'視覺中繼':brain.lamina,'PAM11':brain.reward,'PPL101':brain.aversive}
        brain.activity_sample=index(*range(n));brain.activity_sample_indices=list(range(n))
        brain.observation_number=0;brain.cursor=0
        brain.matrix=torch.sparse_csr_tensor(torch.zeros(n+1,dtype=torch.long,device='cuda'),
            index(),torch.empty(0,device='cuda'),size=(n,n))
        brain.weight=brain.matrix.values()
        brain.plastic=index();brain.plastic_pre=index();brain.plastic_post=index()
        # Two-cell fixture cannot carry the 84-cell full-graph projection.
        from unittest.mock import Mock
        brain.retinal_input=Mock()
        brain.retinal_input.sample.return_value=(np.zeros(2,dtype=np.float32),{})
        brain.reward_plastic=torch.empty(0,dtype=torch.bool,device='cuda')
        brain.baseline=torch.empty(0,device='cuda')
        brain.rest=torch.full((n,),-52.,device='cuda');brain.v=brain.rest.clone()
        for name in ('g','adaptation','trace'):setattr(brain,name,torch.zeros(n,device='cuda'))
        brain.refractory=torch.zeros(n,dtype=torch.int32,device='cuda')
        brain.delay=torch.zeros((2,n),device='cuda')
        bars=[{'time':str(i),'open':'1','close':'1.1','low':'.9','high':'1.2'} for i in range(50)]
        frames=[]
        decision=brain.observe(bars,daily_candles=bars,quarter_hour_candles=bars,
            hourly_candles=bars,activity_callback=frames.append)
        self.assertEqual([f['simulation_ms'] for f in frames],[50,100])
        self.assertEqual(sum(f['total_spikes'] for f in frames),decision['total_spikes'])
        self.assertGreater(decision['total_spikes'],0)
        for frame in frames:
            self.assertEqual(frame['total_spikes'],sum(frame['sample_counts']))
        for stimulus,target,other in [(1,'PAM11','PPL101'),(-1,'PPL101','PAM11'),(.01,'PAM11','PPL101')]:
            frames=[]
            brain.observe(bars,reinforcement=stimulus,daily_candles=bars,
                quarter_hour_candles=bars,hourly_candles=bars,activity_callback=frames.append)
            self.assertGreater(frames[0]['groups_hz'][target],0)
            self.assertEqual(frames[0]['groups_hz'][other],0)
            self.assertTrue(frames[0]['stimulus_active'])
            self.assertFalse(frames[1]['stimulus_active'])

    def test_bounded_history_keeps_real_frame_values(self):
        with tempfile.TemporaryDirectory() as directory:
            publisher=ActivityPublisher(directory)
            for i in range(30):
                publisher.publish({'simulation_ms':i*50,'total_spikes':i,'sample_counts':[i]})
            data=read_activity(directory)
            self.assertEqual(len(data['frames']),24)
            self.assertEqual(data['frames'][0]['total_spikes'],6)
            self.assertEqual(data['frames'][-1]['sample_counts'],[29])
            self.assertEqual(data['source'],'measured_gpu_lif')

    def test_monitor_io_failure_is_nonfatal(self):
        with tempfile.TemporaryDirectory() as directory:
            publisher=ActivityPublisher(directory)
            with patch('neural_activity.atomic_json',side_effect=OSError('disk full')):
                publisher.publish({'total_spikes':2})
            self.assertIsNotNone(publisher.error)
            publisher.publish({'total_spikes':3})
            self.assertIsNone(publisher.error)
            self.assertEqual(read_activity(directory)['frames'][-1]['total_spikes'],3)

    def test_missing_or_corrupt_activity_is_not_fabricated(self):
        with tempfile.TemporaryDirectory() as directory:
            self.assertIsNone(read_activity(directory))
            (Path(directory)/'neural_activity.json').write_text('{broken')
            self.assertIsNone(read_activity(directory))
