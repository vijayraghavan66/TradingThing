import sqlite3

from paper_live_snapshot import snapshot


def test_snapshot_separates_coverage_decisions_and_cash():
    with sqlite3.connect(':memory:') as db:
        db.executescript('''
        create table forecasts(id,model,symbol,version,published,actual);
        create table events(id,forecast,model,at,action,reason,detail);
        create table books(model,cash);
        create table fills(model,side,pnl,fee);
        insert into books values ('lightgbm',900),('catboost',1000);
        insert into forecasts values (1,'lightgbm','A','v1',5,null),
          (2,'lightgbm','A','v2',11,.01),(3,'lightgbm','B','v2',12,null);
        insert into events values (1,1,'lightgbm',9,'HOLD','cost','{"net":0.5}'),
          (2,2,'lightgbm',12,'HOLD','cost','{"net":-0.02}'),
          (3,2,'lightgbm',13,'HOLD','cost','{"net":-0.03}'),
          (4,3,'lightgbm',14,'HOLD','no_quote','{}');
        insert into fills values ('lightgbm','BUY',null,2),('lightgbm','SELL',-100,3);
        ''')
        result = snapshot(db, 10, 20)
        assert result['forecasts'] == [dict(model='lightgbm', all_symbols=2,
                                            recent_symbols=2, forecasts=3, settled=1)]
        assert [r['projected_net'] for r in result['ranked_recorded_cost_checks']] == [-.03]
        assert result['cumulative_accounting_microunits'] == [
            dict(model='catboost', cash=1000, entries=0, closes=0, realized=0, fees=0),
            dict(model='lightgbm', cash=900, entries=1, closes=1, realized=-100, fees=5)]
