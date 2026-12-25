"""Offline full-graph check using archived candles and a copied checkpoint.

No exchange calls. Simulated fills test attribution, not profitability.
"""
import argparse
import copy
from decimal import Decimal as D
import json
from pathlib import Path
import tempfile

import numpy as np
import torch

from bigone_client import neural_trade_context
from decision_context import history_image
from external_markets import reference_image
import fill_memory
from gpu_fly import GPUFly, constraint_image, multiscale_chart, LEARNING, RETINA_VERSION


def validate(directory):
    checkpoint = directory/'before.pt'
    data = json.loads((directory/'validation-candles.json').read_text(encoding='utf-8'))
    bars = [data[k] for k in ('MIN1', 'DAY1', 'MIN15', 'HOUR1')]
    model = GPUFly(checkpoint)
    weights = model.weight[model.plastic].clone()
    rules = dict(quote_scale=4,base_scale=4,min_quote_value='2',max_quote_value='500000',
                 maker_fee_rate='.002',taker_fee_rate='.002')
    constraints = neural_trade_context(D(5), D(10), D('1.56'), D('1.57'), rules)
    history = dict(status='ok',marked_return=-.002,buy_fraction=.05,sell_fraction=.1,
                   hold_fraction=.85,silent_fraction=.5,inventory_change_fraction=.15)
    external = {'sources': {'synthetic': {p:dict(status='ok',return_1=.01,return_8=-.015)
                                          for p in ('15m','1h','1d')}}}

    def sample(series):
        image = reference_image(multiscale_chart(*series), external)
        image = constraint_image(history_image(image, history), constraints)
        retina = model.retinal_input
        old = image[retina.y, retina.x]
        new, stats = retina.sample(image, *series, constraints, external, history)
        return old, new, stats

    before, after, stats = sample(bars)
    changed = []
    for i in range(4):
        a = b = 0
        for step in (-5,-4,-3,-2,-1,1,2,3,4,5):
            test = copy.deepcopy(bars)
            for field in ('open','high','low','close'):
                test[i][-1][field] = float(test[i][-1][field]) * (1 + step / 1000)
            old, new, _ = sample(test)
            a += int(np.any(old != before))
            b += int(np.any(new != after))
        changed.append({'period': ('1m','1d','15m','1h')[i], 'old': a, 'new': b})
    assert all(item['new'] == 10 for item in changed)
    # Same restored state every time. Distinguish delivery to the retina
    # from a change in spike counts or a change in the decoded action.
    probes = []
    for index in (None, None, 0, 2, 3, 1):
        test = copy.deepcopy(bars)
        if index is not None:
            for key in ('open','high','low','close'):
                test[index][-1][key] = float(test[index][-1][key]) * 1.005
        model.restore(checkpoint)
        frames = []
        probe = model.observe(test[0],daily_candles=test[1],quarter_hour_candles=test[2],
                              hourly_candles=test[3],trade_constraints=constraints,
                              recent_context=history,external_trends=external,
                              activity_callback=frames.append)
        if not probes:
            baseline = probe
        probes.append({
            'period': ('1m','1d','15m','1h')[index] if index is not None else 'control',
            'input_changed': probe['retina_sha256'] != baseline['retina_sha256'],
            'spikes_changed': probe['spike_sha256'] != baseline['spike_sha256'],
            'total_spikes': probe['total_spikes'], 'side':probe['side'], 'frames':len(frames)})
    assert all(item['input_changed'] for item in probes[2:])
    model.restore(checkpoint)
    state = dict(base='5',cash='10',reward_reference_equity='17.8')

    def observe(at, pulse):
        batch = fill_memory.evaluate(state, model.last_fill_seq, '1.56', '1.57', at)
        return model.observe(bars[0],daily_candles=bars[1],quarter_hour_candles=bars[2],
                             hourly_candles=bars[3],trade_constraints=constraints,
                             recent_context=history,external_trends=external,
                             reinforcement=pulse,credit_batch=batch)

    for trial in range(1, 41):
        decision = observe(0, (.2, -.2, 0.)[trial % 3])
        if decision['side'] != 'HOLD':
            break
    else:
        raise AssertionError('No active readout in fixture')
    assert torch.equal(model.weight[model.plastic], weights)
    cursor = decision['observation_cursor']
    buy = decision['side'] == 'BUY'
    state['pending'] = {'payload':{'side':'BID' if buy else 'ASK'},**fill_memory.origin(state,cursor)}
    observe(60, .1)
    assert cursor in model.order_traces
    fill_memory.record_fill(state,state.pop('pending'),D('6.996') if buy else D('3'),
                            D('6.90') if buy else D('13.19'),120)
    observe(419, -.1)
    assert torch.equal(model.weight[model.plastic], weights)
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp)/'copy.pt'
        model.save(path)
        model.restore(path)
        due = observe(420, 0.)['learning']
        assert due['matched_fills'] == 1 and due['updated_synapses'] > 0
        assert due['evaluations'][0]['cursor'] == cursor
        updated = model.weight[model.plastic].clone()
        assert torch.all(updated >= model.baseline*.1) and torch.all(updated <= model.baseline)
        model.save(path)
        model.restore(path)
        duplicate = observe(450, .5)['learning']
        assert duplicate['matched_fills'] == 0
        assert torch.equal(updated,model.weight[model.plastic])
    return {'fixture':'archived candles with synthetic context and net inventory changes',
            'neurons':len(model.ids),'connections':model.weight.numel(),'retina':RETINA_VERSION,
            'learning':LEARNING,'sensitivity':changed,'coverage':stats,'paired_probes':probes,
            'observations_until_first_signal':trial,
            'pre_outcome_weight_changes':0,'changed_at_300s':due['updated_synapses'],
            'after_restore_duplicate_weight_changes':0, 'bounds_preserved':True}


if __name__ == '__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory', type=Path)
    print(json.dumps(validate(parser.parse_args().directory), indent=2))
