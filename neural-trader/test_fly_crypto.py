import argparse
import unittest
import numpy as np
import pandas as pd
import torch
from fly_crypto import FlyBrain, features, simulate


class TradingChecks(unittest.TestCase):
    def args(self, **overrides):
        params = dict(capital=10000, fee_bps=10, slippage_bps=5,
                      max_position=.25, max_drawdown=.1, threshold=.003)
        params.update(overrides)
        return argparse.Namespace(**params)

    def bars(self, opens):
        return pd.DataFrame({'timestamp': pd.date_range('2024-01-01', periods=len(opens), freq='h', tz='UTC'),
                             'open': opens, 'close': opens, 'high': np.array(opens)*1.01,
                             'low': np.array(opens)*.99, 'volume': np.ones(len(opens))})

    def test_buy_sell_costs_and_next_open(self):
        df = self.bars([10, 100, 110, 110])
        log, report = simulate([.01, -.01], df, np.array([0, 1]), self.args())
        self.assertEqual(log[0]['price'], 100)
        self.assertAlmostEqual(log[0]['units'], 25)
        self.assertAlmostEqual(report['final_equity_after_exit'], 10242.125)
        self.assertEqual([x['action'] for x in log], ['BUY', 'SELL'])

    def test_risk_halt_stays_flat(self):
        df = self.bars([100, 100, 70, 100, 100])
        log, report = simulate([1., 1., 1.], df, np.array([0, 1, 2]),
                               self.args(max_position=1.))
        self.assertTrue(report['risk_halted'])
        self.assertAlmostEqual(log[-1]['units'], 0)
        self.assertEqual(log[-1]['action'], 'HOLD')

    def test_features_do_not_see_future(self):
        df = self.bars(np.linspace(100, 200, 200))
        before = features(df)
        df.loc[150:, ['open','high','low','close','volume']] *= 3
        after = features(df)
        np.testing.assert_array_equal(before[:102], after[:102])

    def test_projection_frozen_and_sparse(self):
        model = FlyBrain(16, 128)
        self.assertNotIn('projection', dict(model.named_parameters()))
        self.assertTrue(torch.all((model.projection != 0).sum(0) == 6))
        self.assertEqual(model(torch.randn(5, 16)).shape, (5,))


if __name__ == '__main__':
    unittest.main()
