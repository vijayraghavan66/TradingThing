from contextlib import closing
from datetime import datetime
from decimal import Decimal as D
import sqlite3
from zoneinfo import ZoneInfo

import pytest

from app.intel.intraday_paper import ROSTER, connect_inbox, sync
from app.intel.model_paper import ModelPaper
from app.intel.nse_equity_costs import intraday_order
from app.intel.nse_model_worker import Quote
from app.intel.paper_market import NSE_INTRADAY


def epoch(hour, minute, day=9):
    return int(datetime(2026, 12, day, hour, minute, tzinfo=ZoneInfo('Asia/Kolkata')).timestamp())


def publication(db, now, model, expires):
    db.execute('insert into paper_publications values(null,?,?,?,?,?,?,?,?)',
               (model, 'v-'+model, 'X.NS', now-305, now, expires, 100, .03))


def quote(now, depth=50000):
    return {'X.NS': Quote(now, 99.99, 100, depth, 10_000_000)}


@pytest.mark.parametrize('model', ROSTER)
def test_intraday_recovery_does_not_invent_square_off(tmp_path, model):
    t = epoch(14, 30)
    cutoff = epoch(15, 15)
    expires = cutoff-120
    inbox = tmp_path/'inbox.sqlite3'
    with closing(connect_inbox(inbox)) as db, db:
        publication(db,t,model,expires)
    path = tmp_path/'paper.sqlite3'
    book = ModelPaper(path,inbox,NSE_INTRADAY,models=ROSTER)
    book.step(quote(t),t)
    book.step(quote(t+4),t+4)
    assert not book.held()
    book.step(quote(t+5),t+5)
    assert book.held() == {'X.NS'}
    book = ModelPaper(path,inbox,NSE_INTRADAY,models=ROSTER)
    book.step({},cutoff)
    book.step(quote(cutoff+4),cutoff+4)
    book.step(quote(cutoff+5,depth=1),cutoff+5)
    book.step(quote(epoch(15,30)),epoch(15,30))
    assert book.held()
    next_open = epoch(9,16,10)
    book.step(quote(next_open),next_open)
    report = book.report({},next_open,after=0)
    assert not book.held()
    assert any(e['reason']=='session_square_off' and e['action']=='SELL' for e in report['events'])
    b = next(b for b in report['books'] if b['model']==model)
    assert b['realized'] < 0 and b['fees'] > 59_000_000
    assert b['cash'] == NSE_INTRADAY.capital+b['realized']
    assert all(b['realized']==0 for b in report['books'] if b['model']!=model)


def test_intraday_entry_deadline_and_tariff():
    assert NSE_INTRADAY.square_off_at(epoch(15,14)) == epoch(15,15)
    assert NSE_INTRADAY.entry_session(epoch(14,40),epoch(15,14))
    assert not NSE_INTRADAY.entry_session(epoch(14,40),epoch(15,15))
    assert NSE_INTRADAY.square_off_at(epoch(15,30)) is None
    buy,sell = D('8280.16'),D('8256.24')
    assert intraday_order(buy,'BUY') + intraday_order(sell,'SELL',matched_buy=buy) == D('22.39')


def test_inbox_never_replays_history_or_imports_etfs(tmp_path):
    with closing(connect_inbox(tmp_path/'source.db')) as source, closing(connect_inbox(tmp_path/'inbox.db')) as target:
        t = epoch(10,0)
        with source:
            publication(source,t,'lightgbm',t+1200)
        sync(target,source,'base',('lightgbm',),{'X.NS'})
        assert target.execute('select count(*) from paper_publications').fetchone()[0] == 0
        with source:
            publication(source,t+300,'lightgbm',t+1500)
            publication(source,t+600,'catboost',t+1800)
            source.execute("update paper_publications set symbol='GOLD.NS' where model='catboost'")
        sync(target,source,'base',('lightgbm','catboost'),{'X.NS'})
        sync(target,source,'base',('lightgbm','catboost'),{'X.NS'})
        assert target.execute('select model,symbol from paper_publications').fetchall() == [('lightgbm','X.NS')]
