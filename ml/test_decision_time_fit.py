import json

import numpy as np

from decision_time_fit import BAR, QUOTE, benchmark, economics


def test_walk_forward_purges_labels_crossing_fold_boundary():
    rows = []
    for stamp in range(0, 18000, 20):
        features = {k: float((stamp + i) % 31) for i,k in enumerate(BAR+QUOTE)}
        rows.append(dict(decision=stamp, exit_at=stamp+1805, features=json.dumps(features),
                         incumbent=json.dumps({'lightgbm': {'expected': .01}}), net=-.01))
    folds, candidate = benchmark(rows,min_train=20,min_test=20,block=4000)
    assert folds and candidate['fit_label_end'] == rows[-1]['exit_at']
    for f in folds:
        assert f['train_label_end'] < f['test_start']
        assert f['train_rows'] == sum(r['exit_at'] < f['test_start'] for r in rows)
        assert not f['with_quotes']['selected']
        assert f['incumbent_directional']['lightgbm']['net_bps_per_opportunity'] < 0


def test_net_predictions_use_only_buffer_not_fees_again():
    got = economics(np.array([.002,-.003]),np.array([.003,-.004]))
    assert got['selected'] == 1
    assert got['net_bps_per_opportunity'] == 15
