"""Fit and benchmark a bounded challenger on prospectively recorded net labels."""
import argparse
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import time

import numpy as np

BAR = ('ret1','ret3','ret6','ret12','vol_short','vol_long','vol_ratio','bar_range','relative_volume',
       'peer_drift','peer_dispersion','relative_strength','peer_available')
QUOTE = ('quote_move','quote_spread','quote_depth','quote_turnover','quote_age')
BUFFER = .001


def fit(x, y):
    mean, scale = x.mean(axis=0), x.std(axis=0)
    scale[scale < 1e-8] = 1
    z = (x-mean)/scale
    intercept = float(y.mean())
    # Fixed ridge penalty, no threshold/hyperparameter search on the test set.
    weights = np.linalg.solve(z.T@z + np.eye(z.shape[1])*len(y)*.1, z.T@(y-intercept))
    return intercept, mean, scale, weights


def economics(scores, y):
    take = scores > BUFFER
    return {'n': len(y),'mae': float(np.abs(scores-y).mean()), 'selected': int(take.sum()),
            'net_bps_per_opportunity': float(np.where(take,y,0).mean()*1e4),
            'net_bps_per_selected': float(y[take].mean()*1e4) if take.any() else None}


def benchmark(rows, min_train=300, min_test=100, block=86400):
    if not rows:
        return None
    end = int(rows[0]['decision']//block+1)*block
    # Freeze each test block before fitting on outcomes fully known by its start.
    reports, fitted = [], None
    last_label = max(r['exit_at'] for r in rows)
    decoded = [json.loads(r['features']) for r in rows]
    x = np.asarray([[f[k] for k in BAR+QUOTE] for f in decoded])
    y = np.asarray([r['net'] for r in rows])
    stamps = np.asarray([r['decision'] for r in rows])
    labels = np.asarray([r['exit_at'] for r in rows])
    for start in range(end, int(last_label)+1, block):
        tr = (stamps < start) & (labels < start)
        te = (stamps >= start) & (stamps < start+block)
        if start+block+1900 > last_label or tr.sum() < min_train or te.sum() < min_test:
            continue
        quote_fit = fit(x[tr],y[tr])
        report = {'test_start':start,'test_end':start+block,'train_rows':int(tr.sum()),
                  'train_label_end':float(labels[tr].max()),'cash':economics(np.zeros(te.sum()),y[te])}
        for name, cols in [('bar_only',BAR),('with_quotes',BAR+QUOTE)]:
            z = x[:,:len(cols)]
            intercept, mean, scale, weights = quote_fit if name == 'with_quotes' else fit(z[tr],y[tr])
            first = time.perf_counter_ns()
            scores = (z[te]-mean)/scale@weights+intercept
            report[name] = dict(economics(scores,y[te]),batch_ms=(time.perf_counter_ns()-first)/1e6)
        # Matched opportunity and same realized net label. The incumbent is a
        # directional comparator, not a claim to reproduce its entry gate or trades.
        indices = np.flatnonzero(te)
        report['incumbent_directional'] = {}
        for name in ('lightgbm','catboost','kronos-mlx'):
            matched = [(i, json.loads(rows[i]['incumbent']).get(name)) for i in indices]
            matched = [(i,r) for i,r in matched if r is not None]
            if matched:
                idx = np.asarray([i for i,_ in matched])
                mode = np.asarray([r['expected'] > 0 for _,r in matched])
                i, a, s, w = quote_fit
                report['incumbent_directional'][name] = {
                    'n':len(idx), 'selected':int(mode.sum()),
                    'net_bps_per_opportunity':float(np.where(mode,y[idx],0).mean()*1e4),
                    'matched_candidate':economics((x[idx]-a)/s@w+i,y[idx])}
        reports.append(report)
    if reports:
        # Deploy only a frozen research candidate. Its future decisions are journaled, never executed.
        i, a, s, w = fit(x,y)
        fitted = dict(columns=BAR+QUOTE,intercept=i,mean=a.tolist(),scale=s.tolist(),weights=w.tolist(),
                      fit_label_end=float(labels.max()))
    return reports, fitted


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('home',type=Path)
    p.add_argument('--stage',action='store_true',help='write a shadow-only candidate if complete holdouts exist')
    a = p.parse_args()
    with closing(sqlite3.connect((a.home/'decision-time.sqlite3').resolve().as_uri()+'?mode=ro',uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute('begin')
        market, protocol = db.execute('select market,protocol from identity').fetchone()
        counts = dict(db.execute('select state,count(*) from samples group by state'))
        rows = db.execute("select * from samples where state='settled' order by decision,id").fetchall()
    result = benchmark(rows)
    reports, candidate = result or ([],None)
    forward = {}
    for r in rows:
        if r['forecast'] is not None:
            forward.setdefault(r['forecast_version'], []).append(r)
    actual_forward = {version: economics(np.array([r['forecast'] for r in group]),
                                         np.array([r['net'] for r in group]))
                      for version,group in forward.items()}
    print(json.dumps(dict(market=market,counts=counts,folds=reports,
                          prospective_scores=actual_forward, missing_outcomes_excluded=True),allow_nan=False))
    if a.stage and candidate:
        target = a.home/'candidate.json'
        temp = target.with_suffix('.tmp')
        temp.write_text(json.dumps(dict(candidate,market=market,protocol=protocol),allow_nan=False))
        temp.replace(target)


if __name__ == '__main__':
    main()
