"""Isolated fixed-policy forecast evaluation on Binance USDT proxy bars (not Kraken).

Install the optional kronos_mlx package separately. No model is promoted by this script.
"""
import argparse
import json
import resource
import time

import mlx.core as mx
import numpy as np
import pandas as pd
from kronos_mlx import Kronos, KronosPredictor, KronosTokenizer
from data_cache import load


def evaluate(kind, count):
    d = load('BTC', 60).rename(columns=dict(o='open', h='high', l='low', c='close', v='volume'))
    fee, friction, horizon = .004, .001, 12
    model = Kronos.from_pretrained('NeoQuasar/Kronos-' + kind)
    tokenizer = KronosTokenizer.from_pretrained('NeoQuasar/Kronos-Tokenizer-' + ('2k' if kind == 'mini' else 'base'))
    predictor = KronosPredictor(model, tokenizer, max_context=512)
    mx.random.seed(33)
    starts = list(range(int(len(d) * .8), len(d) - horizon + 1, horizon))[-count:]
    if not starts:
        raise ValueError('not enough held-out history')
    forecasts, actual, returns, lat = [], [], [], []
    for start in starts:
        context = d.iloc[start-256:start].reset_index(drop=True)
        target = d.iloc[start:start+horizon]
        x = pd.to_datetime(context.t, unit='s')
        y = pd.Series(pd.date_range(x.iloc[-1] + pd.Timedelta(hours=1), periods=horizon, freq='h'))
        if not np.array_equal(y.astype('datetime64[ns]').astype('int64').to_numpy() // 10**9, target.t.to_numpy()):
            continue
        t0 = time.perf_counter()
        out = predictor.predict(context, x, y, pred_len=horizon, T=1., top_p=.9, sample_count=1, verbose=False)
        lat.append((time.perf_counter() - t0) * 1000)
        last = context.close.iloc[-1]
        prediction = out.close.iloc[-1] / last - 1
        actual.append(target.close.iloc[-1] / last - 1)
        forecasts.append(prediction)
        # Decide before the next open. No shorts, one non-overlapping position, no threshold fitting.
        if prediction > (1+fee)*(1+friction)/((1-fee)*(1-friction))-1:
            returns.append(target.close.iloc[-1]*(1-fee)*(1-friction)/(target.open.iloc[0]*(1+fee)*(1+friction))-1)
    if not actual:
        raise ValueError('No contiguous holdout windows')

    a, f = np.array(actual), np.array(forecasts)
    w = 1. + .1 * np.array(returns)
    curve = np.r_[1., np.cumprod(w)]
    return dict(model=kind, dataset='Binance BTC/USDT hourly proxy', windows=len(a), horizon_hours=horizon,
                start_utc=str(pd.to_datetime(d.iloc[starts[0]].t, unit='s', utc=True)),
                end_utc=str(pd.to_datetime(d.iloc[starts[-1]+horizon-1].t, unit='s', utc=True)),
                forecast_mae=float(np.mean(abs(a-f))), persistence_mae=float(np.mean(abs(a))),
                directional_accuracy=float(np.mean(np.sign(a)==np.sign(f))), fee_per_side=fee,
                spread_slippage_per_side=friction, trades=len(returns), allocation=.1,
                net_return=float(curve[-1]-1), max_drawdown=float(np.max(1-curve/np.maximum.accumulate(curve))),
                win_rate=float(np.mean(np.array(returns)>0)) if returns else None,
                expectancy=float(np.mean(returns)) if returns else None,
                median_inference_ms=float(np.median(lat)), peak_rss_bytes=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
                mlx_peak_bytes=mx.get_peak_memory())


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('model', choices=('mini', 'small'))
    parser.add_argument('--windows', type=int, default=100)
    args = parser.parse_args()
    if args.windows < 1:
        parser.error('--windows must be positive')
    print(json.dumps(evaluate(args.model, args.windows)))
