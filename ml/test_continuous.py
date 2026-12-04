import sqlite3
import time

import numpy as np
import pandas as pd

from continuous import FEATURES, panel, settle, split


def test_purge_and_next_holdout_do_not_reuse_old_test_origins():
    t = np.arange(200) * 300
    frame = pd.DataFrame(dict(ts=t, target=t+1800))
    train, test = split(frame, 50000)
    assert train.target.max() < test.ts.min()
    assert test.ts.min() > 50000


def test_panel_does_not_label_across_gap_and_settlement_requires_exact_target():
    with sqlite3.connect(':memory:') as db:
        db.execute('create table bars(market,symbol,ts,o,h,l,c,v)')
        db.execute('create table predictions(market,symbol,ts,target,actual)')
        t = int(time.time()) // 300 * 300 - 30000
        db.executemany('insert into bars values(?,?,?,?,?,?,?,?)', [
            ('crypto','BTC/USD',t+i*300,100+i,101+i,99+i,100+i,1) for i in range(60) if i != 40])
        d = panel(db,'crypto')
        assert len(d[FEATURES].dropna()) > 5
        assert pd.isna(d.loc[d.ts == t+36*300,'future'].iloc[0])
        db.executemany('insert into predictions values(?,?,?,?,null)', [
            ('crypto','BTC/USD',t+36*300,t+40*300), ('crypto','BTC/USD',t+36*300,t+42*300)])
        settle(db)
        values = db.execute('select actual from predictions order by target').fetchall()
        assert values[0][0] is None
        assert abs(values[1][0] - (142/136-1)) < 1e-12
