"""macOS idle-sleep assertion and durable, read-only worker recovery observer.

Trading ledgers are inspected in read-only transactions. Only their owning workers
may expire orders or execute exits using their existing fresh-quote/session gates.
"""
from __future__ import annotations

import argparse
import fcntl
import json
import logging
import os
import re
import signal
import sqlite3
import subprocess
import tempfile
import time
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import psutil

log = logging.getLogger(__name__)
STATE = Path.home() / 'Library/Application Support/PaperTrade/runtime'
INTERVAL = 10
GAP_SECONDS = 45
IST = ZoneInfo('Asia/Kolkata')


class Journal:
    def __init__(self, path: Path):
        self.db = sqlite3.connect(path, timeout=2)
        self.db.row_factory = sqlite3.Row
        self.db.execute('pragma journal_mode=wal')
        self.db.executescript('''
            create table if not exists state(key text primary key, value text not null);
            create table if not exists events(id integer primary key, identity text unique not null,
                at real not null, kind text not null, service text, detail text not null);
            create table if not exists feeds(service text primary key, at real not null,
                available integer not null, expected integer not null, up_s real not null,
                down_s real not null, unknown_s real not null);
        ''')

    def get(self, key, default=None):
        row = self.db.execute('select value from state where key=?', (key,)).fetchone()
        return json.loads(row[0]) if row else default

    def set(self, key, value):
        self.db.execute('insert or replace into state values(?,?)', (key, json.dumps(value, allow_nan=False)))

    def event(self, identity, at, kind, service='', **detail):
        self.db.execute('insert or ignore into events(identity,at,kind,service,detail) values(?,?,?,?,?)',
                        (identity, at, kind, service, json.dumps(detail, allow_nan=False)))

    def transition(self, key, value, now, kind, service='', **detail):
        previous = self.get(key)
        self.set(key, value)
        if previous != value:
            self.event(f'{key}:{now}', now, kind, service, previous=previous, current=value, **detail)

    def heartbeat(self, now, boot):
        previous = self.get('heartbeat')
        old_boot = self.get('boot')
        if old_boot is not None and old_boot != boot:
            self.event(f'boot:{boot}', now, 'reboot_detected', previous_heartbeat=previous, boot_at=boot)
        if previous is not None and now - previous > GAP_SECONDS:
            self.event(f'gap:{previous}', now, 'monitoring_gap', from_at=previous,
                       to_at=now, seconds=now-previous,
                       cause='reboot' if old_boot != boot else 'sleep_or_monitor_unavailable')
        self.set('heartbeat', now)
        self.set('boot', boot)
        return previous is not None and now - previous > GAP_SECONDS

    def feed(self, service, now, expected, available):
        row = self.db.execute('select * from feeds where service=?', (service,)).fetchone()
        up, down, unknown = (row[k] for k in ('up_s', 'down_s', 'unknown_s')) if row else (0, 0, 0)
        if row:
            delta = max(0, now - row['at'])
            if delta > GAP_SECONDS:
                unknown += delta
            elif row['expected']:
                if row['available']:
                    up += delta
                else:
                    down += delta
        self.db.execute('insert or replace into feeds values(?,?,?,?,?,?,?)',
                        (service, now, int(available), int(expected), up, down, unknown))
        value = 'session_closed' if not expected else 'available' if available else 'unavailable'
        self.transition(f'feed:{service}', value, now, 'feed_availability', service)


def power_events(output: str):
    """Keep only dated sleep/wake facts, never device identifiers or arbitrary logs."""
    for line in output.splitlines():
        match = re.match(r'^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d [+-]\d{4})\s+(\w+)\s+(.*)', line)
        if not match:
            continue
        stamp, action, detail = match.groups()
        if action == 'Sleep' and 'Entering' in detail:
            kind = 'system_sleep'
        elif action in ('Wake', 'DarkWake') and ('Wake from' in detail or 'DarkWake to FullWake' in detail):
            kind = 'system_wake' if action == 'Wake' else 'maintenance_wake'
        else:
            continue
        reason = 'clamshell' if 'Clamshell' in detail else 'idle' if 'Idle Sleep' in detail else 'maintenance' if 'Maintenance' in detail else 'system'
        yield datetime.strptime(stamp, '%Y-%m-%d %H:%M:%S %z').timestamp(), kind, reason


class PowerAssertion:
    def __init__(self):
        self.child = None

    def update(self, enabled):
        if self.child is not None and self.child.poll() is not None:
            code = self.child.returncode
            self.child = None
            raise RuntimeError(f'caffeinate exited unexpectedly: {code}')
        if enabled and self.child is None:
            # -i prevents idle system sleep on battery; -s prevents system sleep on AC.
            # No -d/-u: PaperTrade never requests that the display stay awake.
            self.child = subprocess.Popen(['/usr/bin/caffeinate', '-is', '-w', str(os.getpid())])
        elif not enabled and self.child is not None:
            self.child.terminate()
            self.child.wait(timeout=5)
            self.child = None
        return dict(active=self.child is not None, pid=self.child.pid if self.child else None,
                    flags='-is', display_sleep_allowed=True,
                    limitation='Idle sleep blocked on battery; system sleep assertion on AC only. '
                               'Lid closure, explicit sleep, shutdown and depleted battery can still suspend workers.')


class PowerHistory:
    """pmset history enumeration can be slow; it must never block heartbeats or recovery."""
    def __init__(self):
        self.child = None
        self.output = None
        self.started = 0
        self.status = 'not_scanned'

    def poll(self, now):
        if self.child is not None:
            code = self.child.poll()
            if code is None and now-self.started < 120:
                return []
            if code is None:
                self.close()
                self.status = 'unavailable'
                raise RuntimeError('power history enumeration timed out after 120 seconds')
            self.output.seek(0)
            output = self.output.read().decode('utf-8', errors='replace')
            self.output.close()
            self.child = self.output = None
            if code:
                self.status = 'unavailable'
                raise RuntimeError(f'power history enumeration exited with {code}')
            self.status = 'available'
            return list(power_events(output))
        if not self.started or now-self.started >= 300:
            self.output = tempfile.TemporaryFile()
            self.child = subprocess.Popen(['pmset', '-g', 'log'], stdout=self.output, stderr=self.output)
            self.started = now
            self.status = 'scanning'
        return []

    def close(self):
        if self.child is not None and self.child.poll() is None:
            self.child.terminate()
            self.child.wait(timeout=5)
        if self.output is not None:
            self.output.close()
        self.child = self.output = None


def readonly(path):
    return closing(sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True, timeout=1))


def swing_due(started, market, cadence, now):
    from app.core.market_calendar import _calendar
    tz = IST if market == 'nse' else timezone.utc
    first = datetime.fromtimestamp(started, tz).date()
    today = datetime.fromtimestamp(now, tz).date()
    ordinal = 0
    for days in range((today-first).days + 1):
        day = first + timedelta(days=days)
        if market == 'nse':
            bounds, _ = _calendar(day)
            if bounds is None:
                raise ValueError(f'calendar unavailable for {day}')
            if not bounds:
                continue
            at = datetime.combine(day, bounds[0][0], tz).timestamp()
        else:
            at = datetime.combine(day, datetime.min.time(), tz).timestamp()
        if started < at <= now:
            if ordinal % cadence == 0:
                yield at
            ordinal += 1


def inspect_swing(journal, service, path, market, cadence, now):
    with readonly(path) as db:
        db.row_factory = sqlite3.Row
        started = db.execute('select started from config').fetchone()[0]
        for due in swing_due(started, market, cadence, now):
            plan = db.execute("select created from plans where book='strategy' and due=?", (due,)).fetchone()
            if plan is None and now > due + 900:
                journal.event(f'missed:{service}:{due}', now, 'missed_evaluation', service,
                              due=due, window_end=due+900, recovery='window expired; do not replay entries')
            elif plan is not None and plan['created'] > due + 60:
                journal.event(f'late:{service}:{due}', plan['created'], 'late_evaluation', service,
                              due=due, delay_s=plan['created']-due)
        for plan in db.execute('select * from plans'):
            if now <= plan['due'] + 900:
                continue
            held = {r[0] for r in db.execute('select symbol from position where book=?', (plan['book'],))}
            target = set(json.loads(plan['target']))
            if plan['state'] in ('active', 'exit_pending', 'window_closed') and target-held:
                journal.event(f'expired:{service}:{plan["book"]}:{plan["due"]}', now,
                              'expired_entry_window', service, book=plan['book'], due=plan['due'],
                              unfilled=sorted(target-held), recovery='no late entries; owner retains exits')
            if plan['state'] in ('active', 'exit_pending') and held-target:
                journal.transition(f'swing-exits:{service}:{plan["book"]}', sorted(held-target),
                                   now, 'overdue_exit', service, recovery='owner waits for fresh session quote')


def inspect_model(journal, service, path, now):
    with readonly(path) as db:
        db.row_factory = sqlite3.Row
        for row in db.execute("select id,model,symbol,published,expires from forecasts where state='pending'"):
            if now-row['published'] > 90 or row['expires']-now < 120:
                journal.event(f'expired:{service}:{row["id"]}', now, 'expired_paper_order', service,
                              forecast=row['id'], model=row['model'], symbol=row['symbol'],
                              recovery='owner rejects expired forecast; never replayed')
        positions = [dict(p) for p in db.execute('select model,symbol,expires,exit_due from positions')]
        overdue = [p for p in positions if now >= p['expires'] or (p['exit_due'] is not None and now >= p['exit_due'])]
        journal.transition(f'overdue:{service}', overdue, now, 'position_management', service,
                           recovery='owning worker exits only on fresh delayed quote, depth and session checks')
        # Backfill verifiable deadline overruns, not guessed evaluations during historical sleep.
        for row in db.execute("""select f.id,f.model,f.symbol,f.expires,s.at from forecasts f
                join fills s on s.forecast=f.id where s.side='SELL' and s.at>f.expires+30"""):
            journal.event(f'delayed-exit:{service}:{row["id"]}', row['at'], 'delayed_exit', service,
                          forecast=row['id'], model=row['model'], symbol=row['symbol'],
                          deadline=row['expires'], delay_s=row['at']-row['expires'],
                          classification='actual deadline overrun; not an on-time cash decision')
        return len(positions)


MODEL_PATHS = {
    'nse-intraday': ('pipeline', 'nse-intraday/intraday.sqlite3'),
    'nse-model': ('pipeline', 'nse-model/nse_model_paper.sqlite3'),
    'nse-ensemble': ('pipeline', 'nse-ensemble/ensemble.sqlite3'),
    'nse-cross-section': ('support', 'nse-cross-section/portfolio.sqlite3'),
    'kraken-model': ('root', 'ml/artifacts/continuous/model_paper.sqlite3'),
}


def reconcile(journal, now):
    from app.api import mission_control as mc
    roots = dict(pipeline=mc.PIPELINE, support=mc.SUPPORT, root=mc.BACKEND.parent)
    for service, (home, market, cadence) in mc.SWING_HOMES.items():
        try:
            inspect_swing(journal, service, mc.SUPPORT / home / 'swing.sqlite3', market, cadence, now)
        except (sqlite3.Error, OSError, ValueError, TypeError, KeyError) as exc:
            journal.transition(f'inspect:{service}', str(exc), now, 'reconciliation_error', service)
    for service, (root, relative) in MODEL_PATHS.items():
        try:
            inspect_model(journal, service, roots[root] / relative, now)
        except (sqlite3.Error, OSError, ValueError, TypeError, KeyError) as exc:
            journal.transition(f'inspect:{service}', str(exc), now, 'reconciliation_error', service)
    try:
        with readonly(mc.MICRO_STATE / 'ledger.sqlite3') as db:
            positions = db.execute('select book,symbol,deadline from positions').fetchall()
        overdue = [dict(book=b, symbol=s, deadline=t) for b,s,t in positions if now >= t]
        journal.transition('overdue:micro', overdue, now, 'position_management', 'kraken-microstructure',
                           recovery='owner invalidates unknown queues; exits require executable live depth')
    except sqlite3.Error as exc:
        journal.transition('inspect:micro', str(exc), now, 'reconciliation_error', 'kraken-microstructure')


def recover_worker(journal, service, pid, age, now):
    """No SIGKILL, unloaded-service bootstrap, strategy toggling or ledger writes."""
    if pid is None or age is None or age < 180:
        return
    if now - journal.get(f'restart:{service}', 0) < 600:
        return
    os.kill(pid, signal.SIGTERM)
    journal.set(f'restart:{service}', now)
    journal.event(f'restart:{service}:{now}', now, 'worker_recovery_requested', service,
                  previous_pid=pid, telemetry_age_s=age, method='SIGTERM; launchd KeepAlive',
                  recovery='no forced kill; journal awaits fresh owner heartbeat')


def runtime_summary(state=STATE):
    status = json.loads((state / 'status.json').read_text())
    with readonly(state / 'runtime.sqlite3') as db:
        db.row_factory = sqlite3.Row
        status['history'] = [dict(r, detail=json.loads(r['detail'])) for r in db.execute(
            'select at,kind,service,detail from events order by at desc,id desc limit 80')]
        status['missed_evaluations'] = db.execute("select count(*) from events where kind='missed_evaluation'").fetchone()[0]
        status['feeds'] = [dict(r) for r in db.execute('select * from feeds order by service')]
    status['stale'] = time.time() - status['at'] > GAP_SECONDS
    return status


def run(state):
    from app.api import mission_control as mc
    from app.core.market_calendar import is_market_open
    state.mkdir(parents=True, exist_ok=True, mode=0o700)
    with (state / 'guard.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        journal = Journal(state / 'runtime.sqlite3')
        power = PowerAssertion()
        history = PowerHistory()
        stopping = []
        signal.signal(signal.SIGTERM, lambda *_: stopping.append(True))
        signal.signal(signal.SIGINT, lambda *_: stopping.append(True))
        started = time.time()
        try:
            while not stopping:
                now = time.time()
                errors = []
                with journal.db:
                    gap = journal.heartbeat(now, psutil.boot_time())
                    specs = mc.WORKERS + mc.extra_registry()
                    pids = mc.launchd_pids()
                    workers = [mc.worker_status(spec, pids, now) for spec in specs]
                    # Loaded autonomous experiment owners retain exit duties even when entries are paused.
                    enabled = any(w['loaded'] for w in workers)
                    assertion = power.update(enabled)
                    journal.transition('assertion', assertion['active'], now, 'power_assertion',
                                       flags='-is', display_sleep_allowed=True)
                    for w in workers:
                        journal.transition(f'worker:{w["service"]}', w['health'], now, 'worker_health', w['service'])
                        if gap and w.get('open_positions'):
                            journal.event(f'interrupted:{w["service"]}:{now}', now,
                                          'interrupted_position_management', w['service'],
                                          open_positions=w['open_positions'], recovery='owner revalidates quotes before execution')
                        if now-started > 60:
                            try:
                                recover_worker(journal, w['service'], w['pid'], w.get('age_s'), now)
                            except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
                                errors.append(str(exc))
                    opened = is_market_open(datetime.fromtimestamp(now, timezone.utc))
                    for service, expected in (('market-hub-nse', opened), ('market-hub-kraken', True)):
                        w = next((w for w in workers if w['service'] == service), None)
                        journal.feed(service, now, expected, bool(w and w['health'] == 'healthy' and w.get('fresh_quotes')))
                    reconcile(journal, now)
                    try:
                        since = journal.get('power_cursor', now-86400)
                        events = history.poll(now)
                        for at, kind, reason in events:
                            if at >= since:
                                journal.event(f'power:{at}:{kind}', at, kind, reason=reason)
                        if events:
                            journal.set('power_cursor', max(at for at, _, _ in events)-60)
                    except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
                        errors.append(f'power history unavailable: {exc}')
                status = dict(at=now, started=started, boot_at=psutil.boot_time(), uptime_s=now-psutil.boot_time(),
                              assertion=assertion, autonomous_workers=enabled, errors=errors,
                              power_history=history.status,
                              paper_only=True, recovery='read-only inspection; normal owners retain all trading gates')
                tmp = state / 'status.tmp'
                tmp.write_text(json.dumps(status, allow_nan=False))
                os.replace(tmp, state / 'status.json')
                for error in errors:
                    log.error('%s', error)
                time.sleep(INTERVAL)
        finally:
            power.update(False)
            history.close()
            journal.db.close()


if __name__ == '__main__':
    logging.basicConfig(level=logging.INFO)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--state', type=Path, default=STATE)
    run(parser.parse_args().state)
