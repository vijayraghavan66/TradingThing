from datetime import date, datetime
import sqlite3
import sys
from pathlib import Path

from app.core.market_calendar import IST


def test_coverage_preserves_missing_buckets_and_requires_complete_session(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2]/'ml'))
    from nse_session_coverage import audit
    day = date(2026,12,9)
    opened = IST.localize(datetime(2026,12,9,9,15)).timestamp()
    with sqlite3.connect(':memory:') as db:
        db.execute('create table forecasts(model text,symbol text,published real)')
        for m in ('lightgbm','catboost'):
            db.executemany('insert into forecasts values(?,?,?)', ((m,str(i),opened+3) for i in range(201)))
        incomplete, = audit(db,day,opened+1000)['sessions']
        assert incomplete['passing_tree_bins'] == 1 and not incomplete['session_complete']
        complete, = audit(db,day,opened+375*60)['sessions']
        assert complete['completed_bins'] == 25 and complete['passing_tree_bins']==1
        assert not complete['sustained_coverage']
        assert complete['bins'][1]['coverage']['lightgbm']==0
        assert not audit(db,date(2026,12,25),opened+30*86400)['sessions']
