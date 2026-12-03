from unittest.mock import AsyncMock

import pandas as pd
import pytest

from app.engine import reporting


@pytest.mark.asyncio
async def test_strategy_signals_fill_at_next_open_and_charge_round_trip(monkeypatch):
    bars = pd.DataFrame({'open': [100] * 41 + [110, 120, 130], 'close': [100] * 44})
    monkeypatch.setattr(reporting, 'get_historical_data_auto', AsyncMock(return_value=bars))
    async def generate(self, window, current_price, symbol):
        return {'signal_type': {41: 'buy', 42: 'sell'}.get(len(window), 'hold')}
    monkeypatch.setattr(reporting.EMACrossoverStrategy, 'generate_signals', generate)
    result = await reporting.daily_report.run_isolated_backtest()
    buy, sell = result['trades']
    assert buy['bar'] == 41 and sell['bar'] == 42
    assert buy['price'] == pytest.approx(110 * 1.0005)
    assert sell['price'] == pytest.approx(120 * .9995)
    assert buy['txn'] > 0 and sell['txn'] > 0
    assert result['net_pnl'] == sell['pnl']
