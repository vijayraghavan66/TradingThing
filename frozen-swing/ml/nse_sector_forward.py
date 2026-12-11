"""Isolated NSE sector-relative-strength forward experiment; paper only."""
import argparse
from contextlib import closing
from datetime import timedelta
import fcntl
import json
import math
import os
from pathlib import Path
import sqlite3
import time

from nse_swing_validation import scores
from swing_discovery import panel
from swing_forward import (Book, WINDOW, collect, daily_history, get_analytics_token,
                           run, schedule, sessions)

RULE = 'sector_relative_v1'
HOME = 'swing-forward-nse-sector-v1'


def rank(frame, day, roster, actions):
    dates = [d for d,_ in sessions('nse', day-timedelta(days=145), day-timedelta(days=1))][-66:]
    data = frame[frame.day.isin(dates) & frame.symbol.isin(roster)]
    if len(dates) != 66 or set(data.day) != set(dates) or set(data.symbol) != set(roster):
        raise ValueError('incomplete_recent_panel')
    if set(roster) - actions['covered'].keys():
        raise ValueError('corporate_actions_unavailable')
    score = scores(panel(data,'nse'),actions)['sector_relative'].iloc[-1]
    blocked = {s for s in roster if any(e['date'] == day.isoformat()
                                       for e in actions['covered'][s]['events'])}
    return sorted((s for s,n in score.items() if s not in blocked and math.isfinite(n)),
                  key=lambda s:(-score[s],s)), dates[-1]


def plan(book, client, roster, now, feed):
    ticks = schedule('nse', book.started, now)
    if not ticks:
        return None
    day,due = ticks[-1]
    if now >= due+WINDOW or book.db.execute("select 1 from plans where book='strategy' and due=?",(due,)).fetchone():
        return None
    token = get_analytics_token()
    if not token:
        raise ValueError('analytics_token_unavailable')
    feed.refresh(now)
    history = daily_history(client,'nse',day,roster,feed,token)
    actions = collect(client,token,roster)
    ranked, origin = rank(history,day,roster,actions)
    done = time.time()
    if done >= due+WINDOW:
        raise ValueError('signal_data_arrived_after_execution_window')
    book.plan(due,done,ranked,origin,roster)
    return len(ranked)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--home', required=True, type=Path)
    p.add_argument('--archive', required=True, type=Path)
    p.add_argument('--preview', action='store_true')
    a = p.parse_args()
    archive = json.loads(a.archive.read_text())
    if archive['source'] != 'Upstox V3 daily' or archive['errors'] or len(archive['rows']) != 65:
        p.error('Require the frozen complete 65-equity snapshot')
    roster = sorted(archive['rows'])
    if a.preview:
        from nse_swing_validation import read_archive
        from datetime import date
        data = read_archive(archive)
        day = date.fromisoformat(archive['end'])+timedelta(days=1)
        ranked, origin = rank(data,day,roster,archive['actions'])
        print(json.dumps(dict(origin=str(origin),ranked=len(ranked),roster=len(roster))))
        return
    if a.home.resolve().name != HOME:
        p.error('Dedicated sector experiment home required')
    os.umask(0o077)
    a.home.mkdir(mode=0o700,parents=True,exist_ok=True)
    with (a.home/'worker.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        cfg = a.home/'roster.json'
        expected = dict(market='nse',rule=RULE,roster=roster)
        if cfg.exists():
            if json.loads(cfg.read_text()) != expected:
                p.error('Existing experiment configuration does not match')
        else:
            if (a.home/'swing.sqlite3').exists():
                p.error('Unexpected existing ledger')
            with cfg.open('x') as f:
                json.dump(expected,f)
        with closing(sqlite3.connect(a.home/'swing.sqlite3')) as db:
            book = Book(db,'nse',time.time())
            book.rule = RULE
            run(book,a.home,roster,planner=plan)


if __name__ == '__main__':
    main()
