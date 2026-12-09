import sqlite3
import time

import numpy as np
import pandas as pd

from continuous import FEATURES, init_publications, kronos_context, panel, save_prediction, settle, split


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


def test_publication_is_forward_only_and_immutable():
    with sqlite3.connect(':memory:') as db:
        db.execute('create table versions(version,model)')
        db.execute('create table bars(market,symbol,ts,c)')
        db.execute('''create table predictions(version,market,symbol,ts,target,expected,decision,rationale,actual,
                    unique(version,symbol,ts))''')
        db.execute("insert into versions values('v1','lightgbm')")
        db.execute("insert into bars values('crypto','BTC/USD',300,100)")
        db.execute("insert into predictions values('v1','crypto','BTC/USD',0,1800,.03,'BUY','historical',null)")
        init_publications(db)
        start = time.time()
        save_prediction(db,'v1','crypto','BTC/USD',300,2100,.02,.009)
        db.execute('update bars set c=200')
        save_prediction(db,'v1','crypto','BTC/USD',300,2100,.05,.009)
        model,feature,published,target,anchor,edge = db.execute('''select model,feature_ts,published,expires,anchor,expected
            from paper_publications''').fetchone()
        assert (model,feature,target,anchor,edge)==('lightgbm',300,2400,100,.02)
        assert start <= published <= time.time()


def test_nse_publication_requires_opt_in_and_does_not_replay():
    with sqlite3.connect(':memory:') as db:
        db.execute('create table versions(version,model)')
        db.execute('create table bars(market,symbol,ts,c)')
        db.execute('''create table predictions(version,market,symbol,ts,target,expected,decision,rationale,actual,
                    unique(version,symbol,ts))''')
        db.execute("insert into versions values('v1','lightgbm')")
        db.executemany('insert into bars values(?,?,?,?)', [('nse','NIFTYBEES.NS',t,100) for t in (300,600)])
        init_publications(db)
        save_prediction(db,'v1','nse','NIFTYBEES.NS',300,2100,.02,.013)
        save_prediction(db,'v1','nse','NIFTYBEES.NS',300,2100,.02,.013,publish_nse=True)
        save_prediction(db,'v1','nse','NIFTYBEES.NS',600,2400,.02,.013,publish_nse=True)
        assert db.execute('select symbol,feature_ts from paper_publications').fetchall() == [('NIFTYBEES.NS',600)]


def test_rolling_kronos_context_is_recent_and_has_no_missing_bars():
    end = 900 * 401
    stamps = np.arange(end-48*3600,end,300)
    raw = pd.DataFrame(dict(ts=stamps,o=100,h=102,l=99,c=101,v=2))
    t,bars = kronos_context(raw,end+30)
    assert t==end-300 and len(bars)==48
    assert bars.index[-1].timestamp()==end-3600
    assert (bars.v==24).all()
    assert kronos_context(raw.drop(index=5),end+30) is None
    assert kronos_context(raw,end+901) is None
