import json
import sqlite3

import pytest
from trade_forensics import audit


def test_attribution_keeps_forecast_horizon_and_execution_separate():
    db = sqlite3.connect(':memory:')
    db.executescript('''
        create table fills(id, forecast, model, side, at, price, quantity, fee, pnl, cash_delta);
        create table forecasts(id, symbol, version, anchor, expected, actual, published, expires);
        create table events(id, forecast, action, reason, detail);
        insert into forecasts values(1,'test','v1',100,.03,-.01,1,60);
        insert into fills values(1,1,'m','BUY',10,'101','2',500000,null,-202500000);
        insert into fills values(2,1,'m','SELL',40,'100','2',500000,-3000000,199500000);
    ''')
    db.executemany('insert into events values(?,1,?,?,?)', [
        (1, 'BUY', 'entry', json.dumps(dict(price='101', ask=100.5, bid=99.5, net=.02))),
        (2, 'SELL', 'signal_only', '{}'),
        (3, 'SELL', 'horizon', json.dumps(dict(price='100', ask=101.5, bid=100.5))),
    ])
    db.commit()
    row, = audit(db)
    assert row['net'] == -3 and row['gross'] == -2 and row['fees'] == 1
    assert row['mid_move'] == 2 and row['spread'] == 2 and row['slippage'] == 2
    assert row['money_rounding'] == 0 and row['exit_reason'] == 'horizon'
    assert row['expected'] == .03 and row['realized_horizon_return'] == -.01
    assert row['quote_friction_proxy'] == pytest.approx(.02 + 1/202)
    assert row['hold_seconds'] == 30
