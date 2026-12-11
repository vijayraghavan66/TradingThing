"""Snapshot official corporate actions for research-only event-session exclusion.

A successful response is not proof of complete action history or adjusted candles.
Never guess a factor from a price gap or apply an event to a different ISIN.
"""
import argparse
from datetime import datetime, timezone
import gzip
import json
import os
from pathlib import Path
import time

import httpx

from app.core.keychain import get_analytics_token
from app.intel.nse_model_worker import BASE, MASTER, instruments


def collect(client, token, symbols):
    response = client.get(MASTER)
    response.raise_for_status()
    keys = instruments(json.loads(gzip.decompress(response.content)))
    if set(symbols) - keys.keys() or any(not keys[s].startswith('NSE_EQ|INE') for s in symbols):
        raise ValueError('Use verified ordinary equity symbols')
    covered, failures = {}, {}
    for symbol in symbols:
        isin = keys[symbol].split('|')[1]
        try:
            response = client.get(f'{BASE}/v2/fundamentals/{isin}/corporate-actions',
                                  headers={'Authorization': f'Bearer {token}'})
            response.raise_for_status()
            body = response.json()
            if body.get('status') != 'success' or not isinstance(body.get('data'), list):
                raise ValueError('Unconfirmed response')
            events = []
            for event in body['data']:
                date = datetime.strptime(event['expiry_date'], '%d %b %Y').date().isoformat()
                if not isinstance(event['name'], str) or not event['name'].strip():
                    raise ValueError('Unrecognized action')
                events.append(dict(date=date, name=event['name'], ratio=event.get('ratio')))
            covered[symbol] = dict(isin=isin, events=events)
        except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
            failures[symbol] = type(exc).__name__
        time.sleep(.5)
    return dict(source='Upstox corporate-actions API', retrieved=datetime.now(timezone.utc).isoformat(),
                covered=covered, failures=failures)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('roster', type=Path)
    p.add_argument('snapshot', type=Path)
    args = p.parse_args()
    os.umask(0o077)
    token = get_analytics_token()
    if not token:
        p.error('Upstox Analytics credential unavailable')
    symbols = tuple(dict.fromkeys(json.loads(args.roster.read_text())))
    if not 1 <= len(symbols) <= 100:
        p.error('Invalid roster')
    with httpx.Client(timeout=8, trust_env=False) as client:
        snapshot = collect(client, token, symbols)
    with args.snapshot.open('x') as dest:
        json.dump(snapshot, dest, allow_nan=False)
    print(f'{len(snapshot["covered"])} successful symbol responses; {len(snapshot["failures"])} failures')


if __name__ == '__main__':
    main()
