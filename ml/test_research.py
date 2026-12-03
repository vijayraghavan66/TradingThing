"""Deterministic regression for mark-to-market and simultaneous positions."""
import unittest
import pandas as pd
from research import simulate


class SimulatorTest(unittest.TestCase):
    def test_open_trade_drawdown_uses_market_not_cost(self):
        frame = pd.DataFrame([
            dict(sym='BTC', ent_t=0, ent_o=100, ent_l=99, ent_c=50, ext_c=105, ext_t=120, bar_seconds=60),
            dict(sym='BTC', ent_t=60, ent_o=50, ent_l=49, ent_c=105, ext_c=105, ext_t=180, bar_seconds=60),
        ])
        result = simulate(frame.head(1), 'taker_0.40', frame)
        self.assertEqual(result['trades'], 1)
        self.assertAlmostEqual(result['max_dd_pct'], 16.741, places=3)
        self.assertAlmostEqual(result['net_return_pct'], 1.353, places=3)
