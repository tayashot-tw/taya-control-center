import copy
import json
from pathlib import Path
import unittest

import numpy as np

from retinal_input import RetinalInput, movement_scale


ROOT = Path(__file__).resolve().parent
GRAPH = ROOT / 'data/malecns/graph.npz'


def candles():
    return [{'open': 100., 'high': 101., 'low': 99., 'close': 100.} for _ in range(100)]


def context():
    constraints = {'BUY': {'minimum_fraction': .25, 'feasible': True},
                   'SELL': {'minimum_fraction': .75, 'feasible': False},
                   'maker_fee_rate': '.002', 'taker_fee_rate': '.002', 'round_trip_fee_rate': '.004'}
    trends = {'sources': {'venue': {p: {'status': 'ok', 'return_1': .01, 'return_8': -.01}
                                    for p in ('15m', '1h', '1d')}}}
    history = {'status': 'ok', 'marked_return': .001, 'buy_fraction': .3, 'sell_fraction': .2,
               'hold_fraction': .5, 'silent_fraction': .6, 'inventory_change_fraction': .5}
    return constraints, trends, history


class RetinalTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if GRAPH.exists():
            with np.load(GRAPH, allow_pickle=False) as graph:
                cls.uv = graph['uv']
        else:
            cls.uv = np.column_stack((np.linspace(0, 1, 200), np.zeros(200)))
        cls.retina = RetinalInput(cls.uv)

    def setUp(self):
        self.bars = [candles() for _ in range(4)]
        self.image = np.full((180, 320), .02, dtype=np.float32)

    def test_balanced_pairs_leave_other_photoreceptors_intact(self):
        retina = self.retina
        inputs = context()
        sampled, stats = retina.sample(self.image, *self.bars, *inputs)
        self.assertEqual(json.loads(json.dumps(stats)), {
            'channels_active': 27, 'channels_total': 27, 'receptors_used': 84})
        self.assertEqual(sampled.shape, (len(self.uv),))
        self.assertEqual(sampled.dtype, np.float32)
        self.assertEqual(np.unique(retina.groups).size, 84)
        self.assertTrue((retina.y[retina.groups] < 14).all())
        self.assertTrue((self.uv[retina.groups[:, :2], 0] < .5).all())
        self.assertTrue((self.uv[retina.groups[:, 2:], 0] >= .5).all())
        encoded = sampled[retina.groups]
        self.assertGreater(float(encoded.min()) * 24, 7)
        self.assertLessEqual(float(encoded.max()), 1.)
        np.testing.assert_allclose(encoded[:, :2].sum(1), 1.12)
        np.testing.assert_allclose(encoded[:, 2:].sum(1), 1.12)
        unchanged = np.ones(len(sampled), dtype=bool)
        unchanged[retina.groups] = False
        np.testing.assert_array_equal(sampled[unchanged], self.image[retina.y, retina.x][unchanged])
        repeat, _ = RetinalInput(self.uv).sample(self.image, *self.bars, *inputs)
        np.testing.assert_array_equal(sampled, repeat)
        self.assertTrue((self.image == np.float32(.02)).all())

    def test_all_27_scalar_inputs_change_actual_samples(self):
        inputs = context()
        before, _ = self.retina.sample(self.image, *self.bars, *inputs)

        def verify(bars, data):
            after, _ = self.retina.sample(self.image, *bars, *data)
            delta = after - before
            self.assertEqual(np.count_nonzero(delta), 4)
            self.assertEqual(np.count_nonzero(delta > 0), 2)
            self.assertAlmostEqual(float(delta.sum()), 0., places=6)

        for i in range(4):
            for lag in (1, 8):
                bars = copy.deepcopy(self.bars)
                bars[i][-1-lag]['close'] += .1
                verify(bars, inputs)
        for side in ('BUY', 'SELL'):
            for key in ('minimum_fraction', 'feasible'):
                data = copy.deepcopy(inputs)
                bounds = data[0][side]
                bounds[key] = not bounds[key] if key == 'feasible' else .5
                verify(self.bars, data)
        for key in ('maker_fee_rate', 'taker_fee_rate', 'round_trip_fee_rate'):
            data = copy.deepcopy(inputs)
            data[0][key] = '.003'
            verify(self.bars, data)
        for period in ('15m', '1h', '1d'):
            for lag in (1, 8):
                data = copy.deepcopy(inputs)
                data[1]['sources']['venue'][period][f'return_{lag}'] += .01
                verify(self.bars, data)
        for key in inputs[2].keys() - {'status'}:
            data = copy.deepcopy(inputs)
            data[2][key] += .002
            verify(self.bars, data)

    def test_external_limit_and_missing_venue(self):
        local, stats = self.retina.sample(self.image, *self.bars)
        self.assertEqual(stats['channels_active'], 8)
        self.assertEqual(stats['receptors_used'], 32)
        trends = {'external_input_weight': 1., 'sources': {'venue': {
            '15m': {'status': 'ok', 'return_1': .01, 'return_8': .01}}}}
        mixed, stats = self.retina.sample(self.image, *self.bars, external_trends=trends)
        self.assertEqual(stats['channels_active'], 10)
        other = copy.deepcopy(self.bars)
        other[2][-1]['close'] = 101.
        matching, _ = self.retina.sample(self.image, *other)
        np.testing.assert_allclose(mixed, .8 * local + .2 * matching, atol=1e-7)
        trends['sources']['venue']['15m']['status'] = 'unavailable'
        offline, stats = self.retina.sample(self.image, *self.bars, external_trends=trends,
                                            recent_context={'status': 'insufficient_history'})
        np.testing.assert_array_equal(offline, local)
        self.assertEqual(stats['channels_active'], 8)

    def test_invalid_market_input_is_rejected(self):
        for value in (float('nan'), 0, -1, float('inf')):
            self.bars[2][-9]['close'] = value
            with self.assertRaises(ValueError):
                self.retina.sample(self.image, *self.bars)

    def test_scale_excludes_current_bar_and_resists_a_single_outlier(self):
        bars = candles()
        bars[-3]['close'] = 10000.
        self.assertEqual(movement_scale(bars, 1), .03)
        for i, bar in enumerate(bars):
            bar['close'] = 1.1 ** i
        self.assertAlmostEqual(movement_scale(bars, 1), .1)
        scale = movement_scale(bars, 8)
        self.assertAlmostEqual(scale, 1.1**8 - 1)
        bars[-1]['close'] *= 500
        self.assertEqual(movement_scale(bars, 8), scale)

    @unittest.skipUnless(GRAPH.exists(), 'Complete local MaleCNS graph required')
    def test_real_graph_last_bar_perturbations(self):
        from decision_context import history_image
        from external_markets import reference_image
        from gpu_fly import constraint_image, multiscale_chart
        snapshot = ROOT / 'runs/analysis/20261215-213532/validation-candles.json'
        if snapshot.exists():
            data = json.loads(snapshot.read_text(encoding='utf-8'))
            self.bars = [data[k] for k in ('MIN1', 'DAY1', 'MIN15', 'HOUR1')]
        self.assertEqual(len(self.uv), 3335)
        inputs = context()

        def sample(bars):
            image = reference_image(multiscale_chart(*bars), inputs[1])
            image = constraint_image(history_image(image, inputs[2]), inputs[0])
            return self.retina.sample(image, *bars, *inputs)[0]

        before = sample(self.bars)
        for i in range(4):
            for step in (-5, -4, -3, -2, -1, 1, 2, 3, 4, 5):
                with self.subTest(period=i, step=step):
                    bars = copy.deepcopy(self.bars)
                    last = bars[i][-1]
                    for key in ('open', 'high', 'low', 'close'):
                        last[key] = float(last[key]) * (1 + step / 1000)
                    after = sample(bars)
                    selected = self.retina.groups.ravel()
                    self.assertEqual(np.count_nonzero(after[selected] != before[selected]), 8)


if __name__ == '__main__':
    unittest.main()
