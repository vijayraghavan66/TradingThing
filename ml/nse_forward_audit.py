"""Read-only comparison of settled NSE forecasts and version-attributed paper P&L."""
import argparse
from contextlib import closing
import json
from pathlib import Path
import sqlite3


def compare(db):
    db.row_factory = sqlite3.Row
    # Use only the same settled origins; baselines must not benefit from a different sample.
    return [dict(row) for row in db.execute('''
        with sample as (
            select f.*, prior.c as prior_close
            from forecasts f
            left join learning.bars prior on prior.market='nse' and prior.symbol=f.symbol
                 and prior.ts=f.feature_ts-1800 and prior.source='upstox_v3'
                 and 7=(select count(*) from learning.bars x where x.market='nse'
                        and x.symbol=f.symbol and x.ts between f.feature_ts-1800 and f.feature_ts
                        and x.ts%300=0 and x.source='upstox_v3')
        ), fills_by_forecast as (
            select forecast, count(case when side='BUY' then 1 end) as buys,
                   count(case when side='SELL' then 1 end) as sells,
                   sum(fee) as fees, sum(pnl) as pnl from fills group by forecast
        )
        select model, version, expires-feature_ts-300 as horizon_seconds,
               count(distinct symbol) as evaluated_symbols, count(*) as forecasts,
               count(actual) as settled, avg(abs(actual-expected)) as forecast_mae,
               avg(abs(actual)) as cash_forecast_mae,
               count(case when prior_close>0 and actual is not null then 1 end) as matched_samples,
               avg(case when prior_close>0 then abs(actual-expected) end) as matched_model_mae,
               avg(case when prior_close>0 then abs(actual) end) as matched_cash_mae,
               avg(case when prior_close>0 then abs(actual-(anchor/prior_close-1)) end) as matched_momentum_mae,
               avg(case when prior_close>0 then abs(actual+(anchor/prior_close-1)) end) as matched_reversion_mae,
               coalesce(sum(buys),0) as entries, coalesce(sum(sells),0) as completed_trades,
               coalesce(sum(fees),0) as fees_microrupees, coalesce(sum(pnl),0) as realized_microrupees
        from sample left join fills_by_forecast on fills_by_forecast.forecast=sample.id
        group by model,version,horizon_seconds order by model,version,horizon_seconds
    ''')]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('home', type=Path)
    args = parser.parse_args()
    uri = lambda name: (args.home / name).resolve().as_uri()+'?mode=ro'
    with closing(sqlite3.connect(uri('nse_model_paper.sqlite3'), uri=True, timeout=3)) as db:
        db.execute('attach database ? as learning', (uri('learning.db'),))
        db.execute('pragma query_only=on')
        print(json.dumps(compare(db), allow_nan=False))


if __name__ == '__main__':
    main()
