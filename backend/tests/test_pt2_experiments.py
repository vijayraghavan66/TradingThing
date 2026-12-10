"""PaperTrade 2.0: fill realism, book integrity, disposable-ledger lifecycle, telemetry honesty."""
import json
import time
from decimal import Decimal as D

from app.experiments import scalper
from app.experiments.fills import MAKER_FEE, TAKER_FEE, RestingOrder, apply_trade, taker_fill
from app.marketdata.book import OrderBook, kraken_checksum


def order(**kw):
    base = dict(symbol='BTC/USD', side='buy', price=100.0, qty=1.0, queue_ahead=5.0, placed_ts=10, expires_ts=99, purpose='entry')
    return RestingOrder(**{**base, **kw})


def trade(side='sell', price=100.0, qty=1.0, ts=11):
    return dict(symbol='BTC/USD', side=side, price=price, qty=qty, received_ts=ts)


def test_touching_limit_never_fills_without_queue_depletion():
    o = order()
    assert apply_trade(o, trade(qty=4)) == 0          # consumes queue only
    assert o.queue_ahead == 1
    assert apply_trade(o, trade(qty=1.5)) == 0.5      # excess beyond queue fills us
    assert o.filled == 0.5


def test_same_side_and_pre_placement_trades_ignored():
    o = order(queue_ahead=0)
    assert apply_trade(o, trade(side='buy', qty=9)) == 0
    assert apply_trade(o, trade(qty=9, ts=5)) == 0
    assert apply_trade(o, trade(price=100.5, qty=9)) == 0   # above our bid: not ours


def test_trade_through_fills_bounded_by_print_size():
    o = order(queue_ahead=100)
    assert apply_trade(o, trade(price=99.0, qty=0.3)) == 0.3


def test_taker_walks_depth_and_rejects_thin_book():
    book = dict(bids=[[99, 1], [98, 1]], asks=[[101, 1], [102, 1]])
    px, q = taker_fill(book, 'buy', 1.5)
    assert q == 1.5 and abs(px - (101 + 51) / 1.5) < 1e-9
    assert taker_fill(book, 'sell', 3) is None
    assert TAKER_FEE > MAKER_FEE > 0


def test_kraken_checksum_detects_corruption():
    asks = [(D('101.0'), D('1.5'))]; bids = [(D('100.0'), D('2.0'))]
    good = kraken_checksum(asks, bids, 1, 1)
    b = OrderBook('X', 10, 1, 1)
    assert b.snapshot(dict(bids=[dict(price=D('100.0'), qty=D('2.0'))], asks=[dict(price=D('101.0'), qty=D('1.5'))], checksum=good), 1, 1)
    assert not b.update(dict(bids=[dict(price=D('100.0'), qty=D('3.0'))], asks=[], checksum=good), 2, 2)
    assert b.checksum_failures == 1 and not b.valid


def mk_book(bid=100.0, ask=100.1, bq=1.0, aq=1.0):
    return dict(symbol='BTC/USD', bids=[[bid, bq], [bid - 1, 50]], asks=[[ask, aq], [ask + 1, 50]], executable=True, age_s=0.1)


def test_disposable_ledger_full_lifecycle_conserves_cash(tmp_path):
    """Fixture-driven (NOT market-driven) lifecycle: enter -> manage -> exit -> reinvest."""
    L = scalper.Ledger(tmp_path / 'l.sqlite3')
    spec = scalper.Spec('t', 5, 'flow')
    bk = scalper.Book(spec, L)
    feats = scalper.Features()
    now = 1000.0
    for i in range(130):
        feats.on_book(mk_book(100 + (i % 2) * 0.01), now - 130 + i)
    f = feats.vector('BTC/USD', mk_book(), 5, now)
    k = bk.learner.key(spec, f)
    bk.learner.stats[k] = [500, 500 * 0.02, 0]          # force a learned positive edge state
    books = {'BTC/USD': mk_book()}
    bk.scan(now, books, feats)
    assert bk.order and bk.order.side == 'buy'
    bk.work_order(now + 1, books, [trade(price=99.0, qty=5, ts=now + 0.5)])   # trade-through fills
    pos = L.position('t')
    assert pos and pos['qty'] > 0
    bk.manage(pos['deadline'] + 1, pos, {'BTC/USD': mk_book(101, 101.1)}, feats)  # horizon exit, taker
    assert L.position('t') is None
    b = L.book('t')
    fills = L.cx.execute('select side,qty,price,fee,pnl from fills order by id').fetchall()
    assert [r[0] for r in fills] == ['buy', 'sell']
    entry_px, qty, exit_px = fills[0][2], fills[0][1], fills[1][2]
    assert exit_px < 101            # ~5 units vs 1 unit at top bid: taker walked the depth
    expected = (exit_px - entry_px) * qty - qty * entry_px * MAKER_FEE - qty * exit_px * TAKER_FEE
    assert abs(b['realized'] / 1e6 - expected) < 1e-4
    assert abs(b['cash'] - (b['initial'] + b['realized'])) <= 2          # integer micro rounding
    assert b['fees'] == fills[0][3] + fills[1][3]


def test_unfilled_entry_restores_reserved_cash(tmp_path):
    L = scalper.Ledger(tmp_path / 'l.sqlite3')
    bk = scalper.Book(scalper.Spec('t', 5, 'flow'), L)
    bk.order = order(purpose='entry', placed_ts=0, expires_ts=1)
    L.cx.execute('update books set cash=cash-100000000')
    bk.work_order(2, {}, [])
    assert bk.order is None and L.book('t')['cash'] == L.book('t')['initial']


def test_mission_control_never_treats_running_as_healthy_or_trading(tmp_path, monkeypatch):
    from app.api import mission_control as mc
    stale = tmp_path / 's.json'
    stale.write_text(json.dumps(dict(at=time.time() - 3600, error=None, books=[], versions=[])))
    erred = tmp_path / 'e.json'
    erred.write_text(json.dumps(dict(at=time.time(), error='boom', books=[], versions=[])))
    idle = tmp_path / 'i.json'
    idle.write_text(json.dumps(dict(at=time.time(), error=None, fresh_quotes=0, books=[], versions=[])))
    monkeypatch.setattr(mc, 'WORKERS', [('a', 'a', stale, 'books', 1e6, 'INR', False),
                                        ('b', 'b', erred, 'books', 1e6, 'INR', False),
                                        ('c', 'c', idle, 'books', 1e6, 'INR', False),
                                        ('d', 'd', tmp_path / 'missing.json', 'books', 1e6, 'INR', False)])
    monkeypatch.setattr(mc, 'launchd_pids', lambda: {'a': 1, 'b': 1, 'c': 1, 'd': 1})
    monkeypatch.setattr(mc, 'extra_registry', lambda: [])
    monkeypatch.setattr(mc.psutil, 'Process', lambda pid: (_ for _ in ()).throw(mc.psutil.Error()))
    c = mc.mission_control()['counts']
    assert (c['healthy'], c['degraded'], c['unhealthy']) == (1, 1, 2)
    assert c['scanning'] == c['evaluating'] == c['managing'] == 0
    assert c['idle'] == 2 and c['running_workers'] == 4


def test_learning_labels_are_non_overlapping_and_prequential():
    lr = scalper.Learner(5)
    feats = scalper.Features()
    for i in range(20):
        feats.mids['X'].append((float(i), 100.0 + i))
    k = (1, 0, 0)
    took = [lr.observe('X', k, 100.0 + t, float(t), lr.predict(k)[0]) for t in range(0, 12)]
    assert took == [t % 5 == 0 for t in range(12)]        # one label per disjoint 5 s window
    lr.resolve(feats, 4.9, 0.0)
    assert lr.stats[k][0] == 0                            # nothing settles before its horizon (no look-ahead)
    lr.resolve(feats, 10.0, 0.0)
    assert lr.stats[k][0] == 2                            # labels for t=0 and t=5 settled
    assert lr.oos['n'] == 0                               # first predictions had no prior evidence -> not scored
    lr.observe('X', k, 115.0, 15.0, lr.predict(k)[0])
    lr.resolve(feats, 20.0, 0.0)
    assert lr.oos['n'] == 1                               # only predictions frozen from earlier settled labels


def test_learner_state_persists_across_restart(tmp_path):
    p = tmp_path / 'l.sqlite3'
    L = scalper.Ledger(p)
    bk = scalper.Book(scalper.Spec('t', 5, 'flow'), L)
    bk.learner.stats[(1, 0, -1)] = [7, 0.1, 0.01]
    bk.learner.oos.update(n=3, hits=2, signal_n=1, signal_sum=0.002)
    L.save_learner('t', bk.learner.stats, bk.learner.oos)
    L.cx.close()
    bk2 = scalper.Book(scalper.Spec('t', 5, 'flow'), scalper.Ledger(p))
    assert bk2.learner.stats[(1, 0, -1)] == [7, 0.1, 0.01]
    assert bk2.learner.oos['n'] == 3 and bk2.learner.oos['hits'] == 2


def test_mission_control_counts_status_less_ledgers(tmp_path):
    import sqlite3
    from app.api import mission_control as mc
    p = tmp_path / 'shadow.db'
    cx = sqlite3.connect(p)
    cx.executescript("""create table portfolios(name text primary key, market text, capital text, cash text, fees text, realized text, created real);
    create table positions(name text, symbol text, qty text, entry text, entry_fee text, opened real, stop text, take text, peak text);
    create table fills(id integer primary key, name text, symbol text, side text, qty text, price text, fee text, pnl text, reason text, ts real, key text);
    insert into portfolios values('a','nse','100000','99000','10','-1000',0),('b','crypto','1000','900','1','0',0);
    insert into positions values('b','BTC','1','100','0',0,null,null,null);
    insert into fills(name,side) values('a','BUY'),('a','SELL');""")
    cx.commit(); cx.close()
    rows, err = mc.ledger_books('Legacy', p, 'legacy', 'backend', {'backend': 1})
    assert err is None and len(rows) == 2
    a, b = rows
    assert a['equity'] == 99000 and a['closes'] == 1 and a['return_net'] < 0
    assert b['equity'] is None and b['return_net'] is None   # open position without mark: never guessed
