"""A read-only bridge from the existing model worker to live experimental screening."""
from contextlib import closing
import json
import math
import sqlite3
from statistics import mean


def assess(path, now):
    if not path.is_file():
        return []
    with closing(sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True, timeout=2)) as db:
        rows = db.execute('''select p.version,v.model,p.symbol,p.ts,p.target,p.expected,v.metadata
          from predictions p join versions v using(version)
          where p.market='crypto' and p.target>? and p.ts<=? and p.actual is null
          order by p.ts desc limit 128''', (now-300, now-300)).fetchall()
        output, seen, calibration = [], set(), {}
        for version, model, symbol, ts, target, expected, raw in rows:
            key = model, symbol
            if key in seen or not math.isfinite(expected):
                continue
            seen.add(key)
            if version not in calibration:
                errors = sorted(a - e for a, e in db.execute('''select actual,expected from predictions
                    where version=? and actual is not null and target+300<=? order by target desc limit 500''', (version, ts))
                    if math.isfinite(a) and math.isfinite(e))
                if len(errors) >= 30:
                    calibration[version] = (len(errors), mean(errors), errors[int(.1*(len(errors)-1))], errors[int(.9*(len(errors)-1))])
                else:
                    calibration[version] = (len(errors), None, None, None)
            n, bias, low, high = calibration[version]
            validated = json.loads(raw).get('costs_verified') is True
            output.append(dict(model=model, version=version, symbol=symbol, target=target+300,
                               gross=expected, calibration_samples=n, adjusted=None if bias is None else expected+bias,
                               downside=None if low is None else expected+low,
                               upper=None if high is None else expected+high, costs_verified=validated))
        return output


def decision_rows(forecasts, quotes, now):
    from app.intel.signal import COSTS
    rows = []
    fees = COSTS['crypto']['fee_side']
    slip = COSTS['crypto']['slip_side']
    for f in forecasts:
        q = quotes.get(f['symbol'])
        if f['target'] <= now or not q or not 0 < q.bid <= q.ask or q.depth < 50:
            continue
        factor = q.bid / q.ask * (1-fees)/(1+fees) * (1-slip)/(1+slip)
        row = dict(f, friction=1-factor, action='HOLD')
        row['indicative_lower_net'] = None if f['downside'] is None else (1+f['downside'])*factor-1
        # Candle-close model returns are not forward executable validation. Do
        # not turn indicative quantiles into fill permission.
        row['reason'] = 'insufficient_calibration' if f['downside'] is None else 'no_independent_executable_validation'
        rows.append(row)
    return sorted(rows, key=lambda r: -(r['indicative_lower_net'] if r['indicative_lower_net'] is not None else -1))
