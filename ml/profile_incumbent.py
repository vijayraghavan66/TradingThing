"""Isolated incumbent latency sample; never modifies a learning store or paper ledger."""
import argparse
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import time

import continuous
import pandas as pd


def measure(db, home, market):
    read_ms = 0.
    original = pd.read_sql_query

    def timed(*a, **kw):
        nonlocal read_ms
        start = time.perf_counter()
        try:
            return original(*a, **kw)
        finally:
            read_ms += (time.perf_counter()-start)*1000

    start = time.perf_counter()
    pd.read_sql_query = timed
    try:
        latest = db.execute('select max(ts) from bars where market=?', (market,)).fetchone()[0]
        frame = continuous.panel(db,market,inference=market=='nse',now=latest+continuous.STEP if latest else None)
    finally:
        pd.read_sql_query = original
    feature_ms = (time.perf_counter()-start)*1000-read_ms
    if not frame.empty:
        samples = frame.dropna(subset=continuous.FEATURES).groupby('symbol').tail(1)[continuous.FEATURES]
    else:
        samples = frame
    models = {}
    for name in ('lightgbm','catboost') if not samples.empty else ():
        row = db.execute('select version,metadata from versions where market=? and model=? order by created desc,rowid desc limit 1',(market,name)).fetchone()
        if not row:
            continue
        for trial in ('cold','warm'):
            start = time.perf_counter()
            if name == 'lightgbm':
                from lightgbm import Booster
                estimator = Booster(model_file=str(home/f'{row[0]}.txt'))
            else:
                estimator = continuous.model(name)
                estimator.load_model(str(home/f'{row[0]}.cbm'))
            load = (time.perf_counter()-start)*1000
            start = time.perf_counter()
            result = estimator.predict(samples,**({'num_threads':1} if name=='lightgbm' else {}))
            evaluate = (time.perf_counter()-start)*1000
            start = time.perf_counter()
            with closing(sqlite3.connect(':memory:')) as scratch, scratch:
                scratch.execute('create table batch(score real)')
                scratch.executemany('insert into batch values (?)', [(float(r),) for r in result])
            models[f'{name}_{trial}'] = dict(load_ms=load,infer_ms=evaluate,memory_insert_ms=(time.perf_counter()-start)*1000)
    job = db.execute("select finished-started,status from jobs where kind='evaluate'").fetchone()
    return dict(rows=len(frame),sample_symbols=len(samples),read_ms=read_ms,feature_ms=feature_ms,models=models,
                last_backend_evaluation=job)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('home',type=Path)
    p.add_argument('market',choices=('nse','crypto'))
    a = p.parse_args()
    with closing(sqlite3.connect((a.home/'learning.db').resolve().as_uri()+'?mode=ro',uri=True)) as db:
        print(json.dumps(measure(db,a.home,a.market),allow_nan=False))


if __name__ == '__main__':
    main()
