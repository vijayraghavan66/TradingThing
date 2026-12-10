"""Read-only preflight for frozen workers; checks actual provider inputs without planning fills."""
import argparse
from contextlib import closing
from datetime import datetime, timedelta
import json
from pathlib import Path
import sqlite3
import time

import httpx

from swing_forward import (IST, UTC, Quotes, WINDOW, collect, daily_history, get_analytics_token,
                           schedule, score_panel, sessions)
from nse_sector_forward import rank as sector_rank


def inspect(home, client, now):
    config = json.loads((home/'roster.json').read_text())
    market, roster = config['market'], config['roster']
    at = datetime.fromtimestamp(now, IST if market == 'nse' else UTC)
    with closing(sqlite3.connect((home/'swing.sqlite3').resolve().as_uri()+'?mode=ro',uri=True)) as db:
        started, = db.execute('select started from config where market=?',(market,)).fetchone()
        integrity = db.execute('pragma quick_check').fetchone()[0]
        fills = db.execute('select count(*) from fills').fetchone()[0]
        plans = db.execute('select count(*) from plans').fetchone()[0]
    next_day, due = next((d,t) for d,t in sessions(market,at.date(),at.date()+timedelta(days=60))
                         if t>now and schedule(market,started,t)[-1:] == [(d,t)])
    feed = Quotes(client) if market == 'nse' else None
    token = get_analytics_token() if feed else None
    if feed and not token:
        raise ValueError('analytics_token_unavailable')
    begin = time.monotonic()
    if feed:
        feed.refresh(now)
    # Preview only the latest planning date with completed historical inputs now;
    # tomorrow's full NSE panel cannot be verified before today's close.
    data = daily_history(client,market,at.date(),roster,feed,token)
    actions = collect(client,token,roster) if feed else None
    def score(day):
        if config['rule'] == 'sector_relative_v1':
            return sector_rank(data,day,roster,actions)
        return score_panel(market,data,day,roster,actions)
    ranked, origin = score(at.date())
    upcoming_input_ready = False
    try:
        # Kraken's extra daily lag may allow the next plan from already completed data.
        score(next_day)
        upcoming_input_ready = True
    except ValueError:
        pass
    return dict(market=market,integrity=integrity,plans=plans,fills=fills,roster=len(roster),
                next_open=datetime.fromtimestamp(due,at.tzinfo).isoformat(),window_seconds=WINDOW,
                preview_origin=str(origin),preview_ranked=len(ranked),provider_seconds=round(time.monotonic()-begin,2),
                next_panel_available=upcoming_input_ready)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('home',type=Path,nargs='+')
    args = parser.parse_args()
    with httpx.Client(timeout=8,trust_env=False,follow_redirects=False) as client:
        for home in args.home:
            try:
                print(json.dumps(inspect(home,client,time.time())),flush=True)
            except (httpx.HTTPError, ValueError, KeyError, sqlite3.Error, StopIteration) as exc:
                print(json.dumps(dict(worker=home.name,error=str(exc) if isinstance(exc,ValueError)
                                      else type(exc).__name__,
                                      http_status=exc.response.status_code if isinstance(exc,httpx.HTTPStatusError) else None)),flush=True)
