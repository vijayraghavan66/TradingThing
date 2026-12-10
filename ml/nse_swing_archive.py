"""Snapshot official daily NSE data into a new private file, never into a live store."""
import argparse
from datetime import date
import json
import os
from pathlib import Path
import time

import httpx

from app.core.keychain import get_analytics_token
from app.intel.ensemble_paper import Quotes
from nse_action_screen import collect


EXTRA = ('BAJFINANCE KOTAKBANK INDUSINDBK BAJAJFINSV BANKBARODA CANBK '
         'TECHM HCLTECH WIPRO LTIM COFORGE PERSISTENT CIPLA DRREDDY APOLLOHOSP '
         'AUROPHARMA MANKIND TATAPOWER JSWENERGY NHPC GAIL BPCL IOC '
         'EICHERMOT M&M BAJAJ-AUTO HEROMOTOCO TVSMOTOR TATASTEEL JSWSTEEL '
         'HINDALCO JINDALSTEL VEDL ULTRACEMCO GRASIM ASIANPAINT PIDILITIND '
         'BRITANNIA NESTLEIND DABUR GODREJCP TRENT DMART INDIGO ABB SIEMENS').split()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('path', type=Path)
    parser.add_argument('core', type=Path, help='JSON roster of original equities')
    parser.add_argument('--start', type=date.fromisoformat, required=True)
    parser.add_argument('--end', type=date.fromisoformat, required=True)
    args = parser.parse_args()
    if args.start >= args.end or args.end >= date.today() or args.path.exists():
        parser.error('Require a completed date range and a new archive path')
    os.umask(0o077)
    core = sorted(set(json.loads(args.core.read_text())))
    symbols = sorted(set(core) | {s + '.NS' for s in EXTRA})
    token = get_analytics_token()
    if not token:
        parser.error('Analytics credential unavailable')
    rows, errors = {}, {}
    with httpx.Client(timeout=12, trust_env=False, follow_redirects=False) as client:
        feed = Quotes(client)
        feed.refresh(time.time())
        symbols = [s for s in symbols if feed.master.get(s, '').startswith('NSE_EQ|INE')]
        for s in symbols:
            try:
                key = feed.master[s]
                rows[s] = feed.request(
                    f'/v3/historical-candle/{key}/days/1/{args.end}/{args.start}', token)['candles']
            except (httpx.HTTPError, ValueError, KeyError) as exc:
                errors[s] = (exc.response.status_code if isinstance(exc, httpx.HTTPStatusError)
                             else type(exc).__name__)
                if errors[s] == 429:
                    break  # stop rather than crowd live workers or retry aggressively
            time.sleep(.45)
        actions = collect(client, token, sorted(rows)) if rows and 429 not in errors.values() else None
    with args.path.open('x') as dest:
        json.dump(dict(source='Upstox V3 daily', retrieved=time.time(), start=str(args.start),
                       end=str(args.end), core=core, rows=rows, errors=errors, actions=actions), dest,
                  allow_nan=False)
    print(f'{len(rows)} completed history requests, {sum(map(len, rows.values()))} daily rows, '
          f'{len(errors)} history failures, {len(actions["covered"]) if actions else 0} action responses')


if __name__ == '__main__':
    main()
