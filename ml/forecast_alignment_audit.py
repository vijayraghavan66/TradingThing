"""Read-only timing/label/selection audit of incumbent forecast publications."""
import argparse
from contextlib import closing
import json
from pathlib import Path
import sqlite3


def audit(db, market):
    db.row_factory = sqlite3.Row
    db.execute('pragma query_only=on')
    db.execute('begin')
    return [dict(row) for row in db.execute('''select f.model,count(*) as publications,
        min(f.expires-f.feature_ts-300) as min_horizon_s,max(f.expires-f.feature_ts-300) as max_horizon_s,
        round(avg(f.published-f.feature_ts-300),2) as mean_publication_lag_s,
        sum(f.published<f.feature_ts+300 or f.expires<=f.published) as timing_errors,
        sum(p.version is null) as missing_prediction,
        sum(p.version is not null and (p.target+300!=f.expires or abs(f.expected-p.expected)>1e-10)) as label_mismatch,
        sum(x.ts is null) as origin_missing,
        sum(x.ts is not null and abs(x.c-f.anchor)>1e-8*abs(f.anchor)) as anchor_mismatch,
        count(p.actual) as settled,
        sum(case when p.actual is not null and x.c>0 and y.c>0 and abs(p.actual-(1.0*y.c/x.c-1))>1e-9 then 1 else 0 end) as settlement_mismatch,
        sum(f.expected>0) as positive_forecasts,
        avg(case when f.expected>0 then p.actual end) as positive_forecast_mean_actual
        from paper_publications f left join predictions p on p.version=f.version and p.market=? and p.symbol=f.symbol and p.ts=f.feature_ts
        left join bars x on x.market=? and x.symbol=f.symbol and x.ts=f.feature_ts
        left join bars y on y.market=? and y.symbol=f.symbol and y.ts=p.target
        group by f.model order by f.model''', (market, market, market))]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('--market', choices=('nse','crypto'), required=True)
    args = parser.parse_args()
    with closing(sqlite3.connect(args.source.resolve().as_uri()+'?mode=ro', uri=True)) as db:
        print(json.dumps(audit(db,args.market),allow_nan=False))


if __name__ == '__main__':
    main()
