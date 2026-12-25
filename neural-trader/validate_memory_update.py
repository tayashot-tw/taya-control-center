"""Offline paired GPU kernel check; NOT a trading backtest. No exchange imports."""
import argparse
import importlib.util
import json
from pathlib import Path
import torch
from gpu_fly import GPUFly,LEARNING


def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('snapshot',type=Path)
    directory=parser.parse_args().snapshot
    data=json.loads((directory/'validation-candles.json').read_text(encoding='utf-8'))
    spec=importlib.util.spec_from_file_location('legacy_gpu_fly',directory/'legacy_gpu_fly.py')
    legacy=importlib.util.module_from_spec(spec);spec.loader.exec_module(legacy)
    policy_spec=importlib.util.spec_from_file_location('legacy_neural_policy',directory/'legacy_neural_policy.py')
    old_policy=importlib.util.module_from_spec(policy_spec);policy_spec.loader.exec_module(old_policy)
    legacy.decode_activity=old_policy.decode_activity
    result={'scope':'paired_kernel_validation_not_profit_backtest','live_state_written':False,
            'learning_version':LEARNING,'models':{}}
    for name,model in [('baseline',legacy.GPUFly),('candidate',GPUFly)]:
        brain=model(directory/'brain.pt');initial=brain.weight[brain.plastic].clone()
        observations=[]
        for stimulus in (-.2,.2,0.):
            decision=brain.observe(data['MIN1'],reinforcement=stimulus,daily_candles=data['DAY1'],
                quarter_hour_candles=data['MIN15'],hourly_candles=data['HOUR1'])
            observations.append({k:decision.get(k) for k in ('side','hold_reason','left_hz','right_hz',
                'gate_spikes','total_spikes','learning','neural_health','allocation_fraction','evidence_confidence')})
        weights=brain.weight[brain.plastic]
        result['models'][name]={'observations':observations,
            'weight_change_l1':float((weights-initial).abs().sum().item()),
            'finite':bool(torch.isfinite(weights).all().item()),
            'bound_preserved':bool(((weights>=brain.baseline*.1)&(weights<=brain.baseline)).all().item())}
        brain.save(directory/(name+'-validated-brain.pt'))
        del brain,initial,weights
        torch.cuda.empty_cache()
    assert all(x['finite'] and x['bound_preserved'] for x in result['models'].values())
    (directory/'gpu-validation.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
    print(json.dumps(result))


if __name__=='__main__':main()
