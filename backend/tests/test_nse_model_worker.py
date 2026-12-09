from contextlib import closing
from datetime import datetime
import sqlite3

import pytest

from app.intel.model_paper import MODELS, ModelPaper
from app.intel.nse_model_worker import candles, instruments, quotes
from app.intel.paper_market import NSE


NOON = datetime.fromisoformat('2026-12-09T12:00:00+05:30').timestamp()


def data(now, *, depth=500, symbol='NIFTYBEES.NS'):
    key = 'NSE_EQ|INF204KB14I2'
    return quotes({'q': dict(instrument_token=key,timestamp=now*1000,last_trade_time=now*1000,
                             last_price=100,volume=100_000,depth=dict(
                             buy=[dict(price=99.99,quantity=depth)],sell=[dict(price=100,quantity=depth)]))},
                  {symbol:key},now)


@pytest.mark.parametrize('model', MODELS)
def test_nse_delayed_whole_share_fill_and_close(tmp_path, model):
    source = tmp_path/'source.sqlite3'
    ledger = tmp_path/'inr.sqlite3'
    with closing(sqlite3.connect(source)) as db, db:
        db.executescript('''create table paper_publications(id integer primary key,model,version,symbol,
                            feature_ts,published,expires,anchor,expected);
                            create table predictions(version,symbol,ts,actual);''')
        db.execute('insert into paper_publications values(1,?,?,?,?,?,?,?,?)',
                   (model,'nse-v1','NIFTYBEES.NS',NOON-300,NOON,NOON+1800,100,.03))
    book = ModelPaper(ledger,source,NSE)
    book.step(data(NOON),NOON)
    book.step(data(NOON),NOON+6)
    assert not book.held()
    book.step(data(NOON+7),NOON+7)
    first = book.report(data(NOON+7),NOON+7)
    selected = next(b for b in first['books'] if b['model']==model)
    assert selected['positions'][0]['quantity'] == '99'
    assert selected['cash'] < NSE.capital
    assert selected['fees'] > 20_000_000
    assert first['money_unit'] == 'INR microrupee'
    with pytest.raises(ValueError, match='market mismatch'):
        ModelPaper(ledger,source)
    book.step({},NOON+1800)
    # SQLite backup must preserve an open holding and a queued exit deadline.
    recovered = tmp_path/'verified-backup.sqlite3'
    with closing(sqlite3.connect(ledger)) as live, closing(sqlite3.connect(recovered)) as copy:
        live.backup(copy)
        assert copy.execute('pragma integrity_check').fetchone() == ('ok',)
        assert not copy.execute('pragma foreign_key_check').fetchall()
        for table in ('books', 'positions', 'forecasts', 'events', 'fills'):
            sql = f'select * from {table} order by rowid'
            assert live.execute(sql).fetchall() == copy.execute(sql).fetchall()
    book = ModelPaper(recovered,source,NSE)
    assert book.held() == {'NIFTYBEES.NS'}
    book.step(data(NOON+1804),NOON+1804)
    assert book.held()
    book.step(data(NOON+1806,depth=1),NOON+1806)
    assert book.held()
    book.step(data(NOON+1807),NOON+1807,entries=False)
    final = next(b for b in book.report({},NOON+1807)['books'] if b['model']==model)
    assert final['realized'] < 0 and final['equity'] == final['cash'] == NSE.capital+final['realized']


def test_provider_eligibility_and_completed_session_candles():
    key = 'NSE_EQ|INF204KB17I5'
    gold = dict(segment='NSE_EQ',instrument_type='EQ',lot_size=1,isin='INF204KB17I5',
                trading_symbol='GOLDBEES',instrument_key=key)
    assert instruments([gold,gold,dict(gold,lot_size=10)]) == {'GOLDBEES.NS':key}
    assert data(NOON)['NIFTYBEES.NS'].epoch == NOON
    assert not quotes({'q':dict(instrument_token=key,timestamp=NOON)}, {'GOLDBEES.NS':key}, NOON)
    assert candles([[NOON-300,100,101,99,100,50],[NOON,100,101,99,100,50]],'GOLDBEES.NS',NOON) == [
        ('nse','GOLDBEES.NS',int(NOON)-300,100,101,99,100,50,'upstox_v3')]


def test_nse_entry_rejects_crossing_close_and_future_session():
    close = datetime.fromisoformat('2026-12-09T15:30:00+05:30').timestamp()
    assert NSE.entry_session(NOON, NOON+1800)
    assert not NSE.entry_session(close-600, close-30)
    assert not NSE.entry_session(NOON, NOON+86400)
