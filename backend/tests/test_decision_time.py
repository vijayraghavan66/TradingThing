from contextlib import closing
from dataclasses import replace
from types import SimpleNamespace

from app.intel.decision_time import Bar, Features, Journal, features_at
from app.intel.decision_time_worker import completed_on_update
from app.intel.paper_market import KRAKEN


def quote(t, bid=100, ask=100.1, depth=500):
    return SimpleNamespace(epoch=t,bid=bid,ask=ask,depth=depth,turnover=0)


def context():
    state = Features()
    for t in range(300, 7501, 300):
        assert state.append(Bar(t,101,99,100,10),t+300)
    return state


def test_features_reset_on_gap_and_require_fresh_asof_quote():
    state = context()
    assert features_at(state,[state],quote(7799),7800) is None
    assert features_at(state,[state],quote(7800),7800)['peer_available'] == 0
    assert features_at(state,[],quote(7891),7891) is None
    assert not state.append(Bar(7500,101,99,100,10),7800)
    assert state.append(Bar(8100,101,99,100,10),8400)
    assert state.value is None


def test_stream_closes_only_on_new_interval_and_ignores_out_of_order():
    active = {}
    b = Bar(300,101,99,100,1)
    assert completed_on_update(active,'X',b) is None
    changed = replace(b,c=99)
    assert completed_on_update(active,'X',changed) is None
    assert completed_on_update(active,'X',replace(b,ts=0)) is None
    assert completed_on_update(active,'X',replace(b,ts=600)) == changed


def test_delayed_entry_exit_and_net_costs_once(tmp_path):
    journal = Journal(tmp_path/'labels.db',KRAKEN)
    state = context()
    with closing(journal.connect()) as db, db:
        q = quote(7800)
        x = features_at(state,[],q,7800)
        assert journal.record(db,'BTC/USD',state,q,7800,x,{},None)
        assert not journal.record(db,'BTC/USD',state,q,7800,x,{},None)
        journal.advance(db,{'BTC/USD':quote(7804)},7805)
        assert db.execute('select state from samples').fetchone()[0] == 'entry'
        journal.advance(db,{'BTC/USD':quote(7805)},7805)
        journal.advance(db,{'BTC/USD':quote(9605,depth=1)},9605)
        assert db.execute('select state from samples').fetchone()[0] == 'exit'
        journal.advance(db,{'BTC/USD':quote(9606)},9606)
        r = db.execute('select * from samples').fetchone()
        assert r['state'] == 'settled'
        assert abs(r['net']-(r['proceeds']/(r['buy_gross']+r['buy_fee'])-1)) < 1e-12
        assert -.012 < r['net'] < -.008


def test_missing_quote_is_not_flat_return(tmp_path):
    journal = Journal(tmp_path/'missing.db',KRAKEN)
    state = context()
    with closing(journal.connect()) as db, db:
        q = quote(7800)
        journal.record(db,'BTC/USD',state,q,7800,features_at(state,[],q,7800),{},None)
        journal.advance(db,{},7836)
        assert tuple(db.execute('select state,net from samples').fetchone()) == ('entry_missing',None)
