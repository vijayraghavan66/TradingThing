"""Offline research watchlist discovery. Public metadata only; never changes subscriptions."""
from datetime import datetime, timezone
import argparse
import csv
import gzip
import io
import json
import math
from urllib.request import Request, urlopen

NSE = 'https://assets.upstox.com/market-quote/instruments/exchange/NSE.json.gz'
INDEX = {name: f'https://www.niftyindices.com/IndexConstituent/ind_{name}list.csv'
         for name in ('nifty50', 'niftynext50', 'nifty100', 'nifty200')}
KRAKEN = 'https://api.kraken.com/0/public/'


def get(url):
    with urlopen(Request(url, headers={'User-Agent': 'PaperTrade-Research/1.0'}), timeout=12) as response:
        return response.read(16 * 1024 * 1024 + 1)


def nse_universe(instruments, constituents=None):
    isins = None if constituents is None else {row['ISIN Code'].strip() for row in constituents}
    if isins is not None and not isins:
        raise ValueError('Missing index constituents')
    return sorted(({'symbol': row['trading_symbol'] + '.NS', 'instrument_key': row['instrument_key'], 'isin': row['isin']}
                   for row in instruments if row.get('segment') == 'NSE_EQ' and row.get('instrument_type') == 'EQ'
                   and row.get('isin') and row.get('trading_symbol') and row.get('instrument_key') == f"NSE_EQ|{row['isin']}"
                   and (isins is None or row['isin'] in isins)), key=lambda row: row['symbol'])


def crypto_universe(pairs, tickers, minimum_turnover=1_000_000, max_spread_bps=20):
    result = []
    for key, pair in pairs.items():
        if pair.get('status') != 'online' or pair.get('quote') != 'ZUSD' or pair.get('darkpool'):
            continue
        symbol = pair.get('wsname', '')
        if not symbol.endswith('/USD') or key not in tickers:
            continue
        tick = tickers[key]
        try:
            bid, ask, vwap, volume = (float(tick[k][i]) for k, i in (('b', 0), ('a', 0), ('p', 1), ('v', 1)))
        except (ValueError, TypeError, IndexError, KeyError):
            continue
        if not all(math.isfinite(v) for v in (bid, ask, vwap, volume)) or not (0 < bid <= ask and vwap > 0 and volume > 0):
            continue
        midpoint = (bid + ask)/2
        spread_bps = 10_000*(ask-bid)/midpoint
        turnover = vwap*volume
        if spread_bps <= max_spread_bps and turnover >= minimum_turnover:
            result.append(dict(symbol=symbol.replace('XBT/', 'BTC/'), provider_key=key,
                               turnover_usd_24h=round(turnover, 2), spread_bps=round(spread_bps, 4)))
    return sorted(result, key=lambda row: (-row['turnover_usd_24h'], row['spread_bps'], row['symbol']))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--market', choices=('nse', 'crypto'), required=True)
    parser.add_argument('--index', choices=INDEX)
    parser.add_argument('--limit', type=int, default=25)
    args = parser.parse_args()
    if args.limit <= 0 or (args.index and args.market != 'nse'):
        parser.error('Use a positive limit; index applies to NSE only')
    if args.market == 'nse':
        members = list(csv.DictReader(io.StringIO(get(INDEX[args.index]).decode('utf-8-sig')))) if args.index else None
        rows = nse_universe(json.loads(gzip.decompress(get(NSE))), members)
        sources = [NSE] + ([INDEX[args.index]] if args.index else [])
        note = 'Current instrument mapping only; not a historical constituent list or liquidity screen.'
    else:
        def result(endpoint):
            payload = json.loads(get(KRAKEN + endpoint))
            if payload.get('error') or 'result' not in payload:
                raise ValueError(f'Kraken public {endpoint} returned an error')
            return payload['result']
        rows = crypto_universe(result('AssetPairs'), result('Ticker'))
        sources = [KRAKEN + endpoint for endpoint in ('AssetPairs', 'Ticker')]
        note = 'One public REST snapshot. 24h USD turnover >= $1M and spread <= 20bps; not a fill or live subscription.'
    print(json.dumps(dict(market=args.market, index=args.index, sources=sources, note=note,
                          observed_at=datetime.now(timezone.utc).isoformat(), eligible=len(rows), candidates=rows[:args.limit]), indent=2))


if __name__ == '__main__':
    main()
