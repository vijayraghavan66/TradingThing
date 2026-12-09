"""Read-only NSE horizon comparison; never publishes a forecast or fits a model."""
import argparse
from pathlib import Path
import json
import sqlite3

import numpy as np
import pandas as pd

from continuous import economics, split, STEP


def compare(db, since):
    bars = pd.read_sql_query('''select symbol, ts, o, c from bars
        where market='nse' and source='upstox_v3' and ts>=?
        order by symbol,ts''', db, params=(since,))
    if bars.empty:
        return []
    groups = bars.groupby('symbol', sort=False)
    momentum = bars.c / groups.c.shift(6) - 1
    past_contiguous = bars.ts - groups.ts.shift(6) == 6 * STEP
    result = []
    for steps in (6, 12, 24, 36):
        target = bars.ts + steps * STEP
        sample = bars.assign(target=target, future=groups.c.shift(-steps) / bars.c - 1,
                             execution_return=groups.c.shift(-steps) / groups.o.shift(-1) - 1,
                             momentum=momentum)
        # Same-session regular grid only. No bridging missing bars or overnight.
        sample = sample.loc[past_contiguous & (groups.ts.shift(-steps) == target)].sort_values('ts', kind='stable')
        if sample.empty:
            continue
        _, test = split(sample, 0)
        row = dict(minutes=steps * STEP // 60, symbols=int(test.symbol.nunique()),
                   starts=int(test.ts.min()), ends=int(test.target.max()), baselines={})
        for name, signal in [('cash', np.zeros(len(test))), ('momentum', test.momentum),
                             ('reversion', -test.momentum)]:
            row['baselines'][name] = economics(np.asarray(signal), test, .013)
        result.append(row)
    return result


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('database', type=Path)
    p.add_argument('--since', type=int, required=True, help='Earliest candle epoch; bound the research working set')
    args = p.parse_args()
    with sqlite3.connect(args.database.resolve().as_uri() + '?mode=ro', uri=True, timeout=3) as db:
        print(json.dumps(compare(db, args.since), allow_nan=False))


if __name__ == '__main__':
    main()
