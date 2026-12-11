from datetime import date, timedelta
import sqlite3

import pandas as pd
import pytest

from app.intel.entry_shadow_worker import BBO
from app.intel.paper_market import UNIT
import httpx
from swing_forward import Book, DELAY, WINDOW, provider_cooldown, schedule, score_panel, shortlist


@pytest.mark.parametrize('status, retry, expected', [(429, '150', 150), (429, 'x', 60), (429, '2', 60), (503, '120', 0)])
def test_provider_cooldown(status, retry, expected):
    request = httpx.Request('GET', 'https://example.invalid')
    response = httpx.Response(status, headers={'Retry-After': retry}, request=request)
    with pytest.raises(httpx.HTTPStatusError) as exc:
        response.raise_for_status()
    assert provider_cooldown(exc.value) == expected


@pytest.mark.parametrize('market', ['nse', 'kraken'])
def test_next_open_initializes_passive_even_when_strategy_abstains(market):
    from datetime import datetime
    from swing_forward import IST, UTC
    due = int(datetime(2026, 12, 11, 9 if market == 'nse' else 0,
                       15 if market == 'nse' else 0, tzinfo=IST if market == 'nse' else UTC).timestamp())
    symbol = 'AAA.NS' if market == 'nse' else 'XBTUSD'
    with sqlite3.connect(':memory:') as db:
        book = Book(db, market, due-30)
        assert schedule(market, book.started, due)[-1][1] == due
        book.plan(due, due, [], 'frozen', [symbol])
        assert not book.positions('passive')
        q = BBO(due+DELAY, 100, 100.1, 200_000, 10_000_000)
        book.step({symbol: q}, due+DELAY)
        assert not book.positions('strategy')
        assert symbol in book.positions('passive')


def quote(at, bid=100, ask=100.1, depth=1000):
    return BBO(at, bid, ask, depth, 0)


def test_delayed_entry_exit_restart_and_reinvestment(tmp_path):
    path = tmp_path/'book.db'
    t = 1797000000
    with sqlite3.connect(path) as db:
        b = Book(db,'kraken',t-1)
        b.plan(t,t,['XBTUSD'],'a',['XBTUSD','ETHUSD'])
        b.step({'XBTUSD':quote(t),'ETHUSD':quote(t)}, t+DELAY)
        assert not b.positions('strategy')
        b.step({'XBTUSD':quote(t+DELAY,depth=20),'ETHUSD':quote(t+DELAY)}, t+DELAY)
        assert not b.positions('strategy')
        b.step({'XBTUSD':quote(t+DELAY),'ETHUSD':quote(t+DELAY)}, t+DELAY)
        assert list(b.positions('strategy')) == ['XBTUSD']
        entry = b.positions('strategy')['XBTUSD']['cost']
        assert entry <= 250*UNIT
    db.close()
    due = t+10*86400
    with sqlite3.connect(path) as db:
        b = Book(db,'kraken',due)
        assert b.started == t-1
        b.plan(due,due,['ETHUSD'],'b',['XBTUSD','ETHUSD'])
        at = due+WINDOW
        b.step({'XBTUSD':quote(at,110,110.1,10),'ETHUSD':quote(at)},at)
        assert list(b.positions('strategy')) == ['XBTUSD']
        report = b.report({},at)['strategy']
        assert report['equity'] is None and report['plan']['state'] == 'exit_pending'
        b.step({'XBTUSD':quote(at+10,110,110.1),'ETHUSD':quote(at+10)},at+10)
        assert not b.positions('strategy')  # overdue exit yes, stale rebalance entry no
        report = b.report({},at+10)['strategy']
        assert report['closes'] == 1 and report['realized'] > 0 and report['fees'] > 0
        assert report['cash'] == 1000*UNIT+report['realized']
        due += 10*86400
        b.plan(due,due,['ETHUSD'],'c',['XBTUSD','ETHUSD'])
        b.step({'ETHUSD':quote(due+DELAY)},due+DELAY)
        assert b.positions('strategy')['ETHUSD']['cost'] > entry
        b.step({'ETHUSD':quote(due+DELAY+1)},due+DELAY+1)
        assert b.report({},due+DELAY+1)['strategy']['fills'] == 3
        assert db.execute('pragma integrity_check').fetchone()[0] == 'ok'
    db.close()


def test_provider_clock_skew_does_not_advance_delayed_execution():
    from datetime import datetime, timezone
    from app.intel.nse_model_worker import quotes
    now = 1797000000
    def iso(t):
        return datetime.fromtimestamp(t, timezone.utc).isoformat()
    row = dict(instrument_token='token', timestamp=iso(now+.02), last_trade_time=iso(now-1),
               depth={'buy':[{'price':100,'quantity':100}], 'sell':[{'price':100.1,'quantity':100}]},
               last_price=100,volume=100_000)
    def parse(skew):
        return quotes({'row':row}, {'AAA.NS':'token'}, now, clock_skew=skew)
    assert not parse(0)
    assert parse(.25)['AAA.NS'].epoch < now
    row['timestamp'] = iso(now+.251)
    assert not parse(.25)
    row['timestamp'] = iso(now-14.9)
    assert not parse(.25)


def test_schedule_and_retention():
    day = 1796947200
    now = day+21*86400
    result = schedule('kraken',day+60,now)
    assert [t for _, t in result] == [day+n*86400 for n in (1,11,21)]
    assert shortlist(list('abcde'), ['d','e','b'], 2) == ['d','b']


def test_breakout_uses_earlier_completed_bar_and_rejects_gap():
    day = date(2026,12,10)
    dates = [day-timedelta(days=i) for i in range(72,0,-1)]
    rows = [(d,'XBTUSD',100,101,99,100,5) for d in dates]
    rows[-2] = (dates[-2],'XBTUSD',100,110,99,109,10)
    frame = pd.DataFrame(rows,columns=['day','symbol','o','h','l','c','v'])
    assert score_panel('kraken',frame,day,['XBTUSD'],None) == (['XBTUSD'],dates[-2])
    with pytest.raises(ValueError,match='incomplete_recent_panel'):
        score_panel('kraken',frame.drop(40),day,['XBTUSD'],None)
