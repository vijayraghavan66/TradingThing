import json
import sqlite3
import signal

from app.core import runtime_guard as guard
from app.experiments import scalper
from app.experiments.fills import RestingOrder, apply_trade


def test_sleep_history_is_deduplicated_and_contains_no_device_identifiers(tmp_path):
    journal = guard.Journal(tmp_path / 'runtime.sqlite3')
    output = (
        "2026-12-11 11:23:12 +0530 Sleep Entering Sleep state due to 'Clamshell Sleep': private-device-id\n"
        "2026-12-11 15:22:52 +0530 Wake Wake from Deep Idle [CDNVA] device-secret\n")
    for _ in range(2):
        for at, kind, reason in guard.power_events(output):
            journal.event(f'power:{at}:{kind}', at, kind, reason=reason)
    rows = journal.db.execute('select kind,detail from events').fetchall()
    assert [r['kind'] for r in rows] == ['system_sleep', 'system_wake']
    assert 'private-device' not in str([dict(r) for r in rows])


def test_heartbeat_survives_reboot_and_feed_gap_is_unknown(tmp_path):
    path = tmp_path / 'runtime.sqlite3'
    journal = guard.Journal(path)
    with journal.db:
        journal.heartbeat(100, 1)
        journal.feed('kraken', 100, True, True)
        journal.feed('kraken', 110, True, True)
    journal.db.close()
    restarted = guard.Journal(path)
    with restarted.db:
        assert restarted.heartbeat(1000, 900)
        restarted.feed('kraken', 1000, True, False)
        restarted.feed('kraken', 1010, True, False)
    feed = restarted.db.execute('select * from feeds').fetchone()
    assert (feed['up_s'], feed['down_s'], feed['unknown_s']) == (10, 10, 890)
    assert {r[0] for r in restarted.db.execute('select kind from events')} >= {'monitoring_gap', 'reboot_detected'}


def test_guard_owns_only_non_display_assertions(monkeypatch):
    calls = []

    class Child:
        pid = 123
        stopped = False

        def poll(self):
            return None

        def terminate(self):
            self.stopped = True

        def wait(self, timeout):
            assert self.stopped

    def spawn(args):
        calls.append(args)
        return Child()

    monkeypatch.setattr(guard.subprocess, 'Popen', spawn)
    power = guard.PowerAssertion()
    assert power.update(True)['active']
    assert power.update(True)['active']
    assert len(calls) == 1 and calls[0][1] == '-is'
    assert not power.update(False)['active']


def test_missed_evaluation_and_expired_window_do_not_write_swing_ledger(tmp_path):
    path = tmp_path / 'swing.sqlite3'
    with sqlite3.connect(path) as db:
        db.executescript('''create table config(started);
            create table plans(book,due,created,target,state);
            create table position(book,symbol);''')
        # December 10 noon UTC: next Kraken evaluation at Dec 11 00:00 UTC.
        db.execute('insert into config values(?)', (1796904000,))
    journal = guard.Journal(tmp_path / 'runtime.sqlite3')
    before = path.read_bytes()
    guard.inspect_swing(journal, 'swing-kraken', path, 'kraken', 10, 1796948200)
    assert path.read_bytes() == before
    assert journal.db.execute("select count(*) from events where kind='missed_evaluation'").fetchone()[0] == 1
    with sqlite3.connect(path) as db:
        db.execute("insert into plans values('passive',1796947200,1796947683,'[\"XBTUSD\"]','window_closed')")
    before = path.read_bytes()
    guard.inspect_swing(journal, 'swing-kraken', path, 'kraken', 10, 1796948300)
    assert path.read_bytes() == before
    assert journal.db.execute("select count(*) from events where kind='expired_entry_window'").fetchone()[0] == 1


def test_safe_model_reconciliation_reports_expired_entries_and_overdue_exits(tmp_path):
    path = tmp_path / 'model.sqlite3'
    with sqlite3.connect(path) as db:
        db.executescript('''create table forecasts(id,model,symbol,published,expires,state);
            create table positions(model,symbol,expires,exit_due);
            create table fills(forecast,side,at);
            insert into forecasts values(1,'m','X',100,200,'pending');
            insert into positions values('m','Y',200,null);''')
    journal = guard.Journal(tmp_path / 'runtime.sqlite3')
    before = path.read_bytes()
    assert guard.inspect_model(journal, 'model', path, 1000) == 1
    assert path.read_bytes() == before
    kinds = {r[0] for r in journal.db.execute('select kind from events')}
    assert kinds == {'expired_paper_order', 'position_management'}


def test_recovery_is_graceful_rate_limited_and_never_enables_unloaded_workers(tmp_path, monkeypatch):
    journal = guard.Journal(tmp_path / 'runtime.sqlite3')
    calls = []

    monkeypatch.setattr(guard.os, 'kill', lambda pid, sig: calls.append((pid, sig)))
    guard.recover_worker(journal, 'swing-nse', None, 1000, 1000)
    guard.recover_worker(journal, 'swing-nse', 1, 10, 1000)
    assert not calls
    guard.recover_worker(journal, 'swing-nse', 1, 200, 1000)
    guard.recover_worker(journal, 'swing-nse', 1, 210, 1010)
    assert calls == [(1, signal.SIGTERM)]


def test_partial_entry_survives_restart_without_queue_or_learning_reset(tmp_path):
    path = tmp_path / 'ledger.sqlite3'
    ledger = scalper.Ledger(path)
    book = scalper.Book(scalper.Spec('test', 5, 'flow'), ledger)
    order = RestingOrder('BTC/USD', 'buy', 100, 2, 0, 100, 105, 'entry')
    apply_trade(order, dict(symbol='BTC/USD', side='sell', price=100, qty=.5, received_ts=101))
    ledger.cx.execute('update books set cash=cash-200000000')
    ledger.save_order('test', order)
    ledger.save_learner('test', {(1, 0, 0): [300, 6, 1]}, dict(n=20, hits=12, signal_n=0, signal_sum=0))
    ledger.cx.close()
    recovered = scalper.Ledger(path)
    book = scalper.Book(scalper.Spec('test', 5, 'flow'), recovered)
    recovered.cx.execute('begin')
    scalper.recover_orders(recovered, [book], 1000, 'restart_queue_unknown')
    recovered.cx.execute('commit')
    pos = recovered.position('test')
    assert pos['qty'] == .5 and pos['deadline'] == 106
    assert recovered.book('test')['cash'] == 949875000
    assert book.order is None
    assert book.learner.stats[(1, 0, 0)][0] == 300 and book.learner.oos['n'] == 20
    assert recovered.cx.execute('select count(*) from pending_orders').fetchone()[0] == 0


def test_post_expiry_trade_cannot_fill_and_partial_exit_keeps_remaining_position(tmp_path):
    order = RestingOrder('BTC/USD', 'buy', 100, 2, 0, 100, 105, 'entry')
    assert apply_trade(order, dict(symbol='BTC/USD', side='sell', price=100, qty=2, received_ts=105)) == 0
    assert apply_trade(order, dict(symbol='BTC/USD', side='sell', price=100, qty=2, received_ts=106)) == 0
    ledger = scalper.Ledger(tmp_path / 'ledger.sqlite3')
    book = scalper.Book(scalper.Spec('test', 5, 'flow'), ledger)
    ledger.cx.execute("insert into positions values('test','BTC/USD',2,100,500000,100,105,100,99,'test')")
    book.order = RestingOrder('BTC/USD', 'sell', 101, 2, 0, 101, 105, 'exit',
                             filled=.5, cost=50.5, last_fill_ts=102)
    book.cancel(1000, 'wake_queue_unknown')
    pos = ledger.position('test')
    assert pos['qty'] == 1.5 and pos['entry_fee'] == 375000
    assert book.order is None


def test_learning_and_order_journal_commit_atomically_and_survive_unclean_close(tmp_path):
    path = tmp_path / 'ledger.sqlite3'
    ledger = scalper.Ledger(path)
    stats = {(1, 0, 0): [300, 6, 1]}
    ledger.cx.execute('begin')
    ledger.save_learner('test', stats)
    order = RestingOrder('BTC/USD', 'buy', 100, 2, 0, 100, 105, 'entry')
    ledger.save_order('test', order)
    assert ledger.cx.in_transaction
    ledger.cx.execute('commit')
    ledger.cx.execute('begin')
    ledger.save_learner('test', {(1, 0, 0): [301, 6, 1]})
    ledger.save_order('test', None)
    ledger.cx.close()  # A reboot cannot expose half of an unfinished tick.
    restarted = scalper.Ledger(path)
    recovered = {}
    restarted.load_learner('test', recovered)
    assert recovered == stats
    assert restarted.cx.execute('select count(*) from pending_orders').fetchone()[0] == 1
