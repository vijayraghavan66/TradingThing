from contextlib import closing
import sqlite3
from types import SimpleNamespace

import pytest

from app.intel.entry_shadow import Shadow, POLICIES, momentum_context
from app.intel.paper_market import KRAKEN

BASE = 1_800_000_000


def market_quote(at, price=100., depth=500):
    return SimpleNamespace(epoch=at, bid=price, ask=price+.02, depth=depth, turnover=1e7)


@pytest.fixture
def paths(tmp_path):
    source = tmp_path/'source.db'
    with closing(sqlite3.connect(source)) as db, db:
        db.executescript('''create table paper_publications(id integer primary key, model, version, symbol,
                           feature_ts, published, expires, anchor, expected);
                           create table bars(market,symbol,ts,c);''')
        db.execute("insert into paper_publications values(1,'lightgbm','v1','XYZ/USD',?,?,?,?,?)",
                   (BASE-300, BASE, BASE+1800, 100., .004))
    return source, tmp_path/'shadow.sqlite3'


def publish(source, ident=2, feature=BASE-300, published=BASE+1, anchor=100., expected=.004, version='v1'):
    with closing(sqlite3.connect(source)) as db, db:
        db.execute('insert into paper_publications values(?,?,?,?,?,?,?,?,?)',
                   (ident, 'lightgbm', version,'XYZ/USD',feature,published,feature+2100,anchor,expected))


def decisions(s, opportunity):
    with closing(s.connect()) as db:
        return {r['policy']:dict(r) for r in db.execute('select * from decision where opportunity=?', (opportunity,))}


def test_rejected_and_accepted_on_same_delayed_quotes_with_restart(paths):
    source, journal = paths
    s = Shadow(journal, source, KRAKEN, bars_market='crypto', now=BASE)
    publish(source)
    s.ingest(BASE+1)
    q = {'XYZ/USD':market_quote(BASE+4, 98.)}
    s.step(q, BASE+5)
    assert not decisions(s, 2)
    q = {'XYZ/USD':market_quote(BASE+6, 98.)}
    s.step(q, BASE+6)
    d = decisions(s, 2)
    assert d[POLICIES[0]]['accepted'] and not d[POLICIES[1]]['accepted']
    assert d[POLICIES[0]]['probe'] == d[POLICIES[1]]['probe'] == d[POLICIES[3]]['probe']
    assert POLICIES[2] not in d
    s = Shadow(journal, source, KRAKEN, bars_market='crypto', now=BASE+8)
    s.ingest(BASE+8)
    s.step({}, BASE+606)
    assert decisions(s, 2)[POLICIES[2]]['reason'] == 'fresh_reforecast_unavailable'
    s.step({'XYZ/USD':market_quote(BASE+1804, 96.)}, BASE+1805)
    assert s.summary()['paired'][POLICIES[1]]['observed'] == 0
    s.step({'XYZ/USD':market_quote(BASE+1806, 96.)}, BASE+1806)
    with closing(s.connect()) as db:
        p = db.execute('select * from probe').fetchone()
        assert p['state'] == 'settled' and p['net'] < 0 and p['buy_fee'] > 0 and p['sell_fee'] > 0
    assert s.summary()['paired'][POLICIES[1]]['observed'] == 1
    assert s.summary()['opportunities'] == 1
    assert s.summary()['matched'] == 1


def test_refresh_requires_new_completed_context_and_delayed_quote(paths):
    source, journal = paths
    s = Shadow(journal, source, KRAKEN, bars_market='crypto', now=BASE)
    publish(source)
    s.ingest(BASE+1)
    s.step({'XYZ/USD':market_quote(BASE+6,98.)}, BASE+6)
    publish(source, ident=3, feature=BASE, published=BASE+301, anchor=98., expected=.03, version='other')
    publish(source, ident=4, feature=BASE, published=BASE+301, anchor=98., expected=.03)
    with closing(sqlite3.connect(source)) as db, db:
        db.execute("insert into bars values('crypto','XYZ/USD',?,98.)", (BASE,))
    s.ingest(BASE+302)
    s.step({'XYZ/USD':market_quote(BASE+306,98.)}, BASE+306)
    assert POLICIES[2] not in decisions(s, 2)
    s.step({'XYZ/USD':market_quote(BASE+307,98.)}, BASE+307)
    d = decisions(s, 2)
    assert d[POLICIES[2]]['accepted'] and d[POLICIES[2]]['probe'] != d[POLICIES[0]]['probe']
    with closing(s.connect()) as db:
        renewed = db.execute('select forecast,due from probe where id=?', (d[POLICIES[2]]['probe'],)).fetchone()
        assert tuple(renewed) == (4, BASE+2105)


def test_momentum_uses_completed_contiguous_peers_and_missing_outcome_stays_missing(paths):
    source, journal = paths
    s = Shadow(journal, source, KRAKEN, bars_market='crypto', now=BASE)
    with closing(sqlite3.connect(source)) as db, db:
        symbols = ['XYZ/USD'] + [f'P{i}/USD' for i in range(5)]
        db.executemany('insert into bars values(?,?,?,?)',
            [('crypto',sym,BASE-1200+i*300,100+i*(1 if sym.startswith('XYZ') else .1))
             for sym in symbols for i in range(4)] + [('crypto','XYZ/USD',BASE,1)])
    c = momentum_context(source,'crypto',BASE+6,{'XYZ/USD'})['XYZ/USD']
    assert c['relative'] > 0 and c['bar_close'] == BASE
    publish(source, expected=.04)
    s.ingest(BASE+1)
    s.step({'XYZ/USD':market_quote(BASE+6)}, BASE+6)
    assert decisions(s, 2)[POLICIES[3]]['accepted']
    s.step({'XYZ/USD':market_quote(BASE+1806, depth=1)}, BASE+1806)
    s.step({}, BASE+1896)
    with closing(s.connect()) as db:
        assert tuple(db.execute('select state,net from probe').fetchone()) == ('exit_quote_missing', None)


def test_readonly_and_stale_input_is_recorded(paths):
    source, journal = paths
    s = Shadow(journal, source, KRAKEN, bars_market='crypto', now=BASE)
    publish(source, published=BASE-1)
    s.ingest(BASE+91)
    s.step({}, BASE+91)
    assert {d['reason'] for d in decisions(s,2).values()} == {'stale_forecast'}
    with closing(s.connect()) as db:
        assert db.execute('pragma foreign_key_check').fetchone() is None
        assert db.execute("select 1 from sqlite_master where name in ('books','fills','positions')").fetchone() is None
    assert Shadow(journal, source, KRAKEN, bars_market='crypto', now=BASE+99).summary()['matched'] == 1
