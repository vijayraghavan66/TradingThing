"""Mission Control: read-only runtime telemetry projection.

Every count is derived from live worker status files, launchd process state and
ledgers. A running process is NOT considered healthy unless its status file is
fresh and reports no error; it is NOT considered active unless telemetry shows
quotes, evaluations, pending orders or open positions.

Independent virtual books are never summed into a single capital figure.
"""
from __future__ import annotations

import json
import logging
import math
import os
import sqlite3
import subprocess
import time
from contextlib import closing
from pathlib import Path

import psutil
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

router = APIRouter()
logger = logging.getLogger(__name__)
TELEMETRY_ERRORS = (KeyError, TypeError, ValueError, AttributeError, OverflowError)

HOME = Path.home()
SUPPORT = HOME / 'Library/Application Support/PaperTrade'
PIPELINE = HOME / 'Projects/TradingThing-pipeline/backend/var'
BACKEND = Path(__file__).resolve().parents[2]

# label, launchd service, status file, kind, money scale (units per currency unit), currency, frozen
WORKERS = [
    ('Swing NSE trend', 'swing-nse', SUPPORT / 'swing-forward-nse/status.json', 'swing', 1e6, 'INR', True),
    ('Swing Kraken breakout', 'swing-kraken', SUPPORT / 'swing-forward-kraken/status.json', 'swing', 1e6, 'USD', True),
    ('Swing NSE sector-relative v1', 'swing-nse-sector-v1', SUPPORT / 'swing-forward-nse-sector-v1/status.json', 'swing', 1e6, 'INR', True),
    ('NSE intraday models', 'nse-intraday', PIPELINE / 'nse-intraday/status.json', 'books', 1e6, 'INR', False),
    ('NSE model paper', 'nse-model', PIPELINE / 'nse-model/status.json', 'books', 1e6, 'INR', False),
    ('NSE cross-section rotation', 'nse-cross-section', SUPPORT / 'nse-cross-section/status.json', 'books', 1e6, 'INR', False),
    ('NSE ensemble', 'nse-ensemble', PIPELINE / 'nse-ensemble/status.json', 'books', 1e6, 'INR', False),
    ('NSE profit protection', 'nse-profit-protection', SUPPORT / 'profit-protection/state.json', 'protection', 1.0, 'INR', False),
    ('Decision-time crypto', 'decision-time-crypto', SUPPORT / 'decision-time/crypto/status.json', 'shadow', None, None, False),
    ('Decision-time NSE', 'decision-time-nse', SUPPORT / 'decision-time/nse/status.json', 'shadow', None, None, False),
    ('Decision-time NSE stream', 'decision-time-nse-stream', SUPPORT / 'decision-time/nse-stream/status.json', 'shadow', None, None, False),
    ('Entry shadow crypto', 'entry-shadow-crypto', SUPPORT / 'entry-shadow/crypto/status.json', 'shadow', None, None, False),
    ('Entry shadow NSE', 'entry-shadow-nse', SUPPORT / 'entry-shadow/nse/status.json', 'shadow', None, None, False),
]
EXTRA_WORKERS = SUPPORT / 'mission-control/workers.json'  # optional registry for new experiments
STALE_SECONDS = 180
PREFIX = 'com.papertrading.'


def launchd_pids() -> dict[str, int | None]:
    try:
        out = subprocess.run(['launchctl', 'list'], capture_output=True, text=True, timeout=3).stdout
    except (OSError, subprocess.TimeoutExpired):
        return {}
    pids = {}
    for line in out.splitlines():
        parts = line.split('\t')
        if len(parts) == 3 and parts[2].startswith(PREFIX):
            pids[parts[2][len(PREFIX):]] = int(parts[0]) if parts[0].isdigit() else None
    return pids


def read_json(path: Path):
    try:
        return json.loads(path.read_text()), path.stat().st_mtime
    except (OSError, ValueError):
        return None, None


def status_time(d: dict, mtime: float | None) -> float | None:
    for key in ('at', 'updated_at', 'updated'):
        if isinstance(d.get(key), (int, float)):
            return float(d[key])
    return mtime


def marked_money(value, scale):
    if value is None:
        return None
    result = value / scale
    if not math.isfinite(result):
        raise ValueError('non-finite monetary value')
    return result


def book_rows(kind: str, d: dict, scale: float | None, currency: str | None, label: str, frozen: bool):
    rows = []
    if kind == 'swing':
        for name, b in (d.get('books') or {}).items():
            initial = None
            rows.append(dict(name=f'{label} / {name}', equity=marked_money(b['equity'], scale), cash=b['cash'] / scale,
                             realized=b['realized'] / scale, fees=b['fees'] / scale, positions=b['positions'],
                             fills=b['fills'], closes=b['closes'], return_net=b.get('return_net'),
                             win_rate=b.get('win_rate'), profit_factor=b.get('profit_factor'),
                             drawdown=b.get('sampled_drawdown'), initial=initial, currency=currency, frozen=frozen))
    elif kind == 'books':
        versions = d.get('versions') or []
        for b in d.get('books') or []:
            history = [v for v in versions if v['model'] == b['model']]
            entries = sum(v.get('entries') or 0 for v in history)
            exits = sum(v.get('exits') or 0 for v in history)
            initial = b['initial_capital'] / scale
            equity = marked_money(b['equity'], scale)
            rows.append(dict(name=f"{label} / {b['model']}", equity=equity, cash=b['cash'] / scale,
                             realized=b['realized'] / scale, fees=b['fees'] / scale, positions=len(b['positions']),
                             fills=entries + exits, closes=exits,
                             return_net=equity / initial - 1 if initial and equity is not None else None, initial=initial,
                             pending=1 if b.get('pending') else 0, currency=currency, frozen=frozen))
    elif kind == 'protection':
        books = d.get('books') or {}
        for name, r in (d.get('results') or {}).items():
            b = books.get(name, {})
            start = b.get('start')
            rows.append(dict(name=f'{label} / {name}', equity=r['equity'], cash=float(b.get('cash') or 0),
                             realized=None, fees=r.get('fees', 0), positions=sum(1 for q in (b.get('qty') or {}).values() if q),
                             fills=r.get('buys', 0) + r.get('sells', 0), closes=r.get('sells', 0),
                             return_net=r['equity'] / start - 1 if start and r['equity'] is not None else None, initial=start,
                             pending=1 if b.get('pending') else 0, drawdown=r.get('drawdown_pct'),
                             currency=currency, frozen=frozen))
    return rows


def classify(label, service, path, kind, scale, currency, frozen, pids, now):
    d, mtime = read_json(path)
    pid = pids.get(service)
    loaded = service in pids
    w = dict(label=label, service=service, kind=kind, frozen=frozen, pid=pid, loaded=loaded,
             status_file=str(path), books=[], errors=[], phase='unknown')
    if d is None:
        w.update(health='stopped' if not pid else 'unhealthy', phase='no_telemetry', age_s=None)
        w['errors'].append('status file missing or unreadable')
        return w
    at = status_time(d, mtime)
    age = now - at if at else None
    w['age_s'] = round(age, 1) if age is not None else None
    err = d.get('error') or d.get('model_error') or (d.get('errors') or None)
    if err:
        w['errors'].append(str(err)[:300])
    if not pid:
        w['health'] = 'stopped'
    elif err:
        w['health'] = 'unhealthy'
    elif age is None or age > STALE_SECONDS:
        w['health'] = 'degraded'
        w['errors'].append(f'status stale ({int(age or -1)}s)')
    else:
        w['health'] = 'healthy'
    if scale:
        w['books'] = book_rows(kind, d, scale, currency, label, frozen)
    fresh = d.get('fresh_quotes', d.get('quotes', d.get('recent_scan_quotes', 0))) or 0
    w['fresh_quotes'] = fresh
    positions = sum(b['positions'] for b in w['books'])
    if kind == 'swing':
        pending = sum(1 for b in (d.get('books') or {}).values()
                      if (b.get('plan') or {}).get('state') in ('active', 'exit_pending'))
    else:
        pending = len(d.get('next_pending') or []) + sum(b.get('pending', 0) for b in w['books'])
    events = d.get('events') or []
    recent_eval = sum(1 for e in events if isinstance(e, dict) and e.get('at') and now - e['at'] < 900
                      and e.get('action') in ('FORECAST', 'HOLD', 'ENTRY', 'EXIT', 'REJECT', 'BUY', 'SELL'))
    w.update(open_positions=positions, pending_orders=pending, recent_evaluations=recent_eval,
             jobs=len(d.get('jobs') or {}), session_open=d.get('session_open', d.get('market_open')),
             paused=d.get('paused') or [])
    if w['health'] in ('stopped', 'unhealthy'):
        w['phase'] = 'inactive'
    elif positions:
        w['phase'] = 'managing'
    elif pending:
        w['phase'] = 'waiting'
    elif recent_eval:
        w['phase'] = 'evaluating'
    elif fresh:
        w['phase'] = 'scanning'
    else:
        w['phase'] = 'idle'  # alive but no market input: not counted as trading
    w['latency'] = {k: v for k, v in (d.get('metrics') or {}).items() if isinstance(v, dict) and 'p50' in v}
    w['latency'].update({f'stage:{k}': v for k, v in (d.get('profile_ms') or {}).items() if isinstance(v, dict) and v.get('p50') is not None})
    w['learning'] = {v['model']: v['learning'] for v in d.get('versions') or [] if isinstance(v, dict) and v.get('learning')}
    if d.get('trade_stream'):
        w['trade_stream'] = d['trade_stream']
    w['recent_events'] = [e for e in events[-25:] if isinstance(e, dict)]
    if pid:
        try:
            p = psutil.Process(pid)
            with p.oneshot():
                w['resources'] = dict(cpu_pct=p.cpu_percent(interval=None), rss_mib=round(p.memory_info().rss / 2**20, 1),
                                      threads=p.num_threads(), uptime_s=round(now - p.create_time()))
        except psutil.Error:
            pass
    return w


def worker_status(spec, pids, now):
    try:
        worker = classify(*spec, pids, now)
        json.dumps(worker, allow_nan=False)
        return worker
    except TELEMETRY_ERRORS as exc:
        label, service, path, kind, _, _, frozen = spec
        logger.exception('Invalid telemetry for worker %s (%s)', service, path)
        return dict(label=label, service=service, kind=kind, frozen=frozen, pid=pids.get(service),
                    loaded=service in pids, status_file=str(path), books=[], health='unhealthy',
                    phase='no_telemetry', age_s=None, errors=[f'invalid telemetry: {type(exc).__name__}: {exc}'])


def operational_benchmark():
    path = BACKEND / 'paper_trading.db'
    try:
        with closing(sqlite3.connect(f'file:{path}?mode=ro', uri=True, timeout=2)) as cx:
            p = cx.execute('select initial_capital,current_capital,cash_balance,unrealized_pnl,realized_pnl,'
                           'total_entry_costs,total_exit_costs from portfolios where id=1').fetchone()
            n, closes = cx.execute("select count(*),count(case when upper(side)='SELL' then 1 end) "
                                   'from trades where portfolio_id=1').fetchone()
            v = cx.execute('select count(*) from positions where portfolio_id=1 and quantity>0').fetchone()[0]
            # Latest marked valuation (paise) is authoritative; portfolios.current_capital is only updated on fills.
            mark = cx.execute("select observed_at,equity,cash,realized,unrealized,initial from portfolio_valuations "
                              "where market='nse' and portfolio_id=1 order by bucket desc limit 1").fetchone()
    except sqlite3.Error as exc:
        return dict(name='Original operational (benchmark)', error=str(exc))
    if p is None:
        return dict(name='Original operational (benchmark)', error='portfolio 1 missing')
    initial, current, cash, unreal, real, ec, xc = p
    marked_at = None
    if mark:
        marked_at, current, cash, real, unreal, initial = mark[0], *(x / 100 for x in mark[1:])
    return dict(name='Original operational (benchmark)', equity=current, cash=cash, realized=real,
                unrealized=unreal, fees=ec + xc, positions=v, fills=n, closes=closes, initial=initial,
                return_net=current / initial - 1 if initial else None, currency='INR', frozen=True, benchmark=True,
                marked_at=marked_at)


def operational_crypto():
    name = 'Operational Kraken / USD'
    try:
        with closing(sqlite3.connect((BACKEND / 'paper_trading.db').resolve().as_uri() + '?mode=ro',
                                     uri=True, timeout=2)) as cx:
            cx.execute('begin')
            p = cx.execute('select initial_capital,cash_balance,realized_pnl,total_entry_costs,'
                           'total_exit_costs,total_trades from crypto_portfolios where id=1').fetchone()
            if p is None:
                raise ValueError('crypto portfolio 1 missing')
            positions = cx.execute('select count(*) from crypto_positions where portfolio_id=1 and quantity>0').fetchone()[0]
            fills, closes = cx.execute("select count(*),count(case when upper(side)='SELL' then 1 end) "
                                       'from crypto_fills where portfolio_id=1').fetchone()
        initial, cash, realized, entry_fees, exit_fees, legacy_count = p
        # Without a fresh executable mark, an open holding cannot be valued from cached position prices.
        equity = cash if not positions else None
        return dict(name=name, initial=initial, cash=cash, equity=equity, realized=realized,
                    unrealized=0 if not positions else None, fees=entry_fees + exit_fees,
                    positions=positions, fills=fills, closes=closes, legacy_trade_count=legacy_count,
                    return_net=equity/initial-1 if equity is not None and initial else None,
                    currency='USD', frozen=False, valuation_kind='cash_only' if not positions else 'unmarked',
                    note='Legacy trade counter is not reconstructed fill history; it is excluded from recorded fills/closes.')
    except (sqlite3.Error, *TELEMETRY_ERRORS) as exc:
        logger.exception('Operational crypto ledger unavailable')
        return dict(name=name, error=str(exc))


SWING_HOMES = {'swing-nse': ('swing-forward-nse', 'nse', 20), 'swing-kraken': ('swing-forward-kraken', 'kraken', 10),
               'swing-nse-sector-v1': ('swing-forward-nse-sector-v1', 'nse', 20)}
SWING_WINDOW_S = 900


def swing_comparisons(now):
    """Compare actual controls on common recorded session-minutes, never forward-fill a missing mark."""
    out = []
    for service, (home, market, _) in SWING_HOMES.items():
        if market != 'nse':
            continue
        item = dict(service=service, initial=100_000.0, currency='INR',
                    valuation_kind='historical_net_liquidation_estimate',
                    timing='Matched recorded IST session-minute; source timestamps are minute buckets, not exact simultaneous quotes.',
                    cost_basis='Actual entry fees plus the frozen worker bid/slippage/delivery-exit-fee liquidation policy.',
                    benchmark='Actual passive control, including cash and unfilled whole-share allocations; not a fully invested index.')
        try:
            path = SUPPORT / home / 'swing.sqlite3'
            with closing(sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True, timeout=2)) as cx:
                cx.row_factory = sqlite3.Row
                cx.execute('begin')
                item['started'] = cx.execute("select started from config where market='nse'").fetchone()[0]
                due = dict(cx.execute("select book,min(due) from plans where book in ('strategy','passive') group by book"))
                item['comparison_start'] = max(due.values()) if len(due) == 2 else None
                params = (item['comparison_start'],)
                matched = """from checkpoints s join checkpoints p on p.at=s.at and p.book='passive'
                    where s.book='strategy' and s.equity is not null and p.equity is not null and s.at>=?"""
                item['matched_minutes'] = cx.execute('select count(*) ' + matched, params).fetchone()[0]
                rows = cx.execute("""select date(s.at,'unixepoch','+19800 seconds') as session,
                    max(s.at) as at """ + matched + ' group by session order by at desc limit 90', params).fetchall()
                history = []
                for row in reversed(rows):
                    pair = cx.execute("""select s.equity,p.equity """ + matched + ' and s.at=?', (*params, row['at'])).fetchone()
                    strategy, passive = (marked_money(v, 1e6) for v in pair)
                    history.append(dict(session=row['session'], at=row['at'], strategy_nlv=strategy, passive_nlv=passive,
                                        strategy_return=strategy/item['initial']-1,
                                        passive_return=passive/item['initial']-1,
                                        excess_return=(strategy-passive)/item['initial']))
                item['history'] = history
                item['latest'] = history[-1] if history else None
                item['mark_age_s'] = now-history[-1]['at'] if history else None
                item['books'] = {}
                for book in ('strategy', 'passive'):
                    fills = cx.execute("""select count(*) as fills,count(case when side='SELL' then 1 end) as closes,
                        coalesce(sum(fee),0) as fees,coalesce(sum(pnl),0) as realized,max(at) as last_fill
                        from fills where book=?""", (book,)).fetchone()
                    held = {r[0] for r in cx.execute('select symbol from position where book=?', (book,))}
                    cash = cx.execute('select balance from cash where book=?', (book,)).fetchone()[0]
                    pnl = fills['realized']/1e6
                    unchanged = bool(history and (fills['last_fill'] is None or fills['last_fill'] < history[-1]['at']))
                    nlv = history[-1][f'{book}_nlv'] if history else None
                    item['books'][book] = dict(realized=pnl, fees_paid=fills['fees']/1e6,
                        fills=fills['fills'], closes=fills['closes'], positions=len(held), cash=cash/1e6,
                        ledger_as_of=now, unrealized_liquidation_pnl=nlv-item['initial']-pnl if unchanged else None)
                    if book == 'passive':
                        plan = cx.execute("select target from plans where book='passive' order by due limit 1").fetchone()
                        target = set(json.loads(plan[0])) if plan else set()
                        item['passive_coverage'] = dict(target_symbols=len(target), held_symbols=len(held),
                                                       unfilled_symbols=sorted(target-held), cash=cash/1e6)
                json.dumps(item, allow_nan=False)
        except (sqlite3.Error, *TELEMETRY_ERRORS) as exc:
            logger.exception('Swing comparison unavailable: %s', service)
            item = dict(service=service, error=f'{type(exc).__name__}: {exc}')
        out.append(item)
    return out


def next_swing_evaluations(now: float | None = None, horizon_days: int = 60):
    """Exact next scheduled evaluation per frozen swing book, recomputed with the SAME rule the workers use
    (`ml/swing_forward.schedule`): sessions after `started`, every `cadence`-th session open; NSE opens from the
    verified calendar (09:15 IST), Kraken at 00:00 UTC. Read-only; returns None when the calendar is unknown."""
    from datetime import datetime, time as dtime, timedelta, timezone
    from zoneinfo import ZoneInfo
    from app.core.market_calendar import _calendar
    ist, utc = ZoneInfo('Asia/Kolkata'), timezone.utc
    now = now or time.time()
    out = {}
    for service, (home, market, cadence) in SWING_HOMES.items():
        d, _ = read_json(SUPPORT / home / 'status.json')
        started = (d or {}).get('started')
        if not started:
            out[service] = dict(next=None, reason='status_unavailable'); continue
        tz = ist if market == 'nse' else utc
        day = datetime.fromtimestamp(started, tz).date()
        ticks, unknown = [], False
        for i in range(400):
            dd = day + timedelta(days=i)
            if market == 'kraken':
                t = datetime.combine(dd, dtime.min, utc).timestamp()
            else:
                bounds, _ = _calendar(dd)
                if bounds is None:
                    unknown = True; break
                if not bounds:
                    continue
                t = datetime.combine(dd, bounds[0][0], ist).timestamp()
            if t > started:
                ticks.append(t)
            if len(ticks) > cadence * 3 and ticks[-1] > now + horizon_days * 86400:
                break
        due = ticks[::cadence]
        upcoming = [t for t in due if t + SWING_WINDOW_S > now]
        out[service] = dict(market=market, cadence_sessions=cadence, window_s=SWING_WINDOW_S,
                            next=upcoming[0] if upcoming else None,
                            following=upcoming[1] if len(upcoming) > 1 else None,
                            in_window=bool(upcoming and upcoming[0] <= now),
                            reason=None if upcoming else ('calendar_unavailable' if unknown else 'beyond_horizon'))
    return out


def extra_registry():
    d, _ = read_json(EXTRA_WORKERS)
    out = []
    if d is not None and not isinstance(d, list):
        logger.error('Invalid worker registry: expected a list: %s', EXTRA_WORKERS)
        return out
    for e in d or []:
        try:
            out.append((e['label'], e['service'], Path(e['status']), e.get('kind', 'books'),
                        e.get('scale', 1e6), e.get('currency', 'INR'), False))
        except (KeyError, TypeError):
            logger.exception('Invalid worker registry entry in %s', EXTRA_WORKERS)
            continue
    return out


# Ledgers written by in-process or non-status workers. Read-only; marks only when no open positions
# (an unmarked open position yields equity=None, never a guessed value).
LEDGERS = [
    ('Legacy shadow', BACKEND / 'shadow.db', 'legacy', 'backend'),
    ('NSE intraday rotation', PIPELINE / 'nse-intraday/rotation.sqlite3', 'legacy', 'nse-intraday'),
    ('Kraken model paper', BACKEND.parent / 'ml/artifacts/continuous/model_paper.sqlite3', 'model', 'backend'),
]


def ledger_books(label, path, kind, owner, pids):
    rows = []
    try:
        with closing(sqlite3.connect(f'file:{path}?mode=ro', uri=True, timeout=2)) as cx:
            if kind == 'legacy':
                q = cx.execute('select name,market,capital,cash,fees,realized from portfolios order by name').fetchall()
                for name, market, cap, cash, fees, real in q:
                    pos = cx.execute('select count(*) from positions where name=?', (name,)).fetchone()[0]
                    n, closes = cx.execute("select count(*),count(case when upper(side)='SELL' then 1 end) from fills where name=?",
                                           (name,)).fetchone()
                    cap, cash = float(cap), float(cash)
                    eq = cash if not pos else None
                    rows.append(dict(name=f'{label} / {name}', equity=eq, cash=cash, realized=float(real or 0),
                                     fees=float(fees or 0), positions=pos, fills=n, closes=closes,
                                     return_net=eq / cap - 1 if eq is not None else None, initial=cap,
                                     currency='INR' if market == 'nse' else 'USD', frozen=False, ledger=str(path)))
            else:
                for model, cash in cx.execute('select model,cash from books order by model').fetchall():
                    pos = cx.execute('select count(*) from positions where model=?', (model,)).fetchone()[0]
                    n, closes, real, fees = cx.execute("select count(*),count(case when side='SELL' then 1 end),"
                                                       "coalesce(sum(pnl),0),coalesce(sum(fee),0) from fills where model=?",
                                                       (model,)).fetchone()
                    eq = cash / 1e6 if not pos else None
                    rows.append(dict(name=f'{label} / {model}', equity=eq, cash=cash / 1e6, realized=real / 1e6,
                                     fees=fees / 1e6, positions=pos, fills=n, closes=closes,
                                     return_net=eq / 1000 - 1 if eq is not None else None, initial=1000.0,
                                     currency='USD', frozen=False, ledger=str(path)))
            json.dumps(rows, allow_nan=False)
    except (sqlite3.Error, *TELEMETRY_ERRORS) as exc:
        logger.exception('Ledger unavailable: %s (%s)', label, path)
        return [], f'{label}: {exc}'
    for r in rows:
        r['writer'] = owner
        r['writer_running'] = bool(pids.get(owner))
    return rows, None


MICRO_STATE = SUPPORT / 'microstructure/kraken'


def micro_ledger():
    return closing(sqlite3.connect(f"file:{MICRO_STATE / 'ledger.sqlite3'}?mode=ro", uri=True, timeout=2))


@router.get('/mission-control/strategy/{book}')
def strategy_detail(book: str):
    """Detailed view for microstructure books (fills, fees/slippage, holding, equity curve)."""
    try:
        with micro_ledger() as cx:
            if not cx.execute('select 1 from books where name=?', (book,)).fetchone():
                raise HTTPException(404, 'unknown book')
            fills = cx.execute('select symbol,side,qty,price,liquidity,fee,slippage,at,purpose,reason,pnl,hold_s '
                               'from fills where book=? order by id desc limit 200', (book,)).fetchall()
            eq = cx.execute('select at,equity from equity where book=? order by at', (book,)).fetchall()
            rej = cx.execute('select reason,n from rejections where book=? order by n desc', (book,)).fetchall()
            agg = cx.execute('select count(*),sum(fee),sum(slippage),sum(case when pnl>0 then 1 else 0 end),'
                             'sum(case when pnl<=0 then 1 else 0 end),avg(hold_s),sum(case when pnl>0 then pnl end),'
                             "sum(case when pnl<0 then -pnl end) from fills where book=?", (book,)).fetchone()
    except sqlite3.Error as exc:
        raise HTTPException(503, f'ledger unavailable: {exc}')
    keys = ('symbol', 'side', 'qty', 'price', 'liquidity', 'fee', 'slippage', 'at', 'purpose', 'reason', 'pnl', 'hold_s')
    day, week = time.time() - 86400, time.time() - 7 * 86400
    def change(since):
        pts = [e for a, e in eq if a >= since]
        return (pts[-1] - pts[0]) / 1e6 if len(pts) > 1 else 0.0
    n, fee, slip, wins, losses, hold, gp, gl = agg
    return dict(book=book, market_driven=True, fills=[dict(zip(keys, f)) for f in fills],
                equity=[dict(at=a, equity=e / 1e6) for a, e in eq[-1440:]],
                rejections=[dict(reason=r, n=k) for r, k in rej],
                summary=dict(fills=n, fees=(fee or 0) / 1e6, slippage=(slip or 0) / 1e6, wins=wins or 0, losses=losses or 0,
                             avg_hold_s=hold, profit_factor=(gp / gl) if gl else None,
                             daily=change(day), weekly=change(week), overall=(eq[-1][1] - 1e9) / 1e6 if eq else 0.0))


class PauseRequest(BaseModel):
    book: str
    paused: bool


@router.post('/mission-control/pause')
def pause(req: PauseRequest):
    """Pause stops NEW entries only; open positions continue to be managed and exited."""
    known = {s.name for s in __import__('app.experiments.scalper', fromlist=['SPECS']).SPECS}
    if req.book not in known:
        raise HTTPException(400, 'pause supported for microstructure experiments only; frozen/incumbent workers are not controllable here')
    path = MICRO_STATE / 'control.json'
    d, _ = read_json(path)
    paused = set((d or {}).get('paused', []))
    (paused.add if req.paused else paused.discard)(req.book)
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(dict(paused=sorted(paused))))
    os.replace(tmp, path)
    return dict(paused=sorted(paused))


@router.get('/mission-control')
def mission_control():
    now = time.time()
    pids = launchd_pids()
    workers = [worker_status(spec, pids, now) for spec in WORKERS + extra_registry()]
    books = [b for w in workers for b in w['books']]
    ledger_errors = []
    crypto = operational_crypto()
    if crypto.get('error'):
        ledger_errors.append(f"Operational crypto: {crypto['error']}")
    else:
        books.append(crypto)
    comparisons = swing_comparisons(now)
    ledger_errors += [f"{c['service']} comparison: {c['error']}" for c in comparisons if c.get('error')]
    for spec in LEDGERS:
        rows, err = ledger_books(*spec, pids)
        books += rows
        if err:
            ledger_errors.append(err)
    bench = operational_benchmark()
    if bench.get('error'):
        ledger_errors.append(f"Benchmark: {bench['error']}")
    portfolios = books + [bench]
    traded = [b for b in portfolios if b.get('fills') or b.get('legacy_trade_count')]
    health = lambda h: sum(1 for w in workers if w['health'] == h)
    phase = lambda p: sum(1 for w in workers if w['phase'] == p)
    vm = psutil.virtual_memory()
    services = sorted(pids)
    counts = dict(
        configured_strategies=len(workers),
        launchd_services=len(services),
        running_workers=sum(1 for w in workers if w['pid']),
        healthy=health('healthy'), degraded=health('degraded'), unhealthy=health('unhealthy'), stopped=health('stopped'),
        scanning=phase('scanning'), evaluating=phase('evaluating'), waiting=phase('waiting'),
        managing=phase('managing'), idle=phase('idle'),
        pending_orders=sum(w.get('pending_orders', 0) for w in workers),
        training_jobs=sum(w.get('jobs', 0) for w in workers),
        open_positions=sum(b.get('positions') or 0 for b in portfolios),
        completed_trades=sum(b.get('closes') or 0 for b in portfolios),
        portfolios=len(portfolios),
        profitable_portfolios=sum(1 for b in traded if (b.get('return_net') or 0) > 0),
        losing_portfolios=sum(1 for b in traded if (b.get('return_net') or 0) < 0),
        untraded_portfolios=len(portfolios) - len(traded),
        worker_errors=sum(len(w['errors']) for w in workers) + len(ledger_errors),
        unmarked_portfolios=sum(1 for b in portfolios if b.get('equity') is None),
        workers_with_fresh_quotes=sum(1 for w in workers if w.get('fresh_quotes')),
    )
    try:
        schedule = next_swing_evaluations(now)
    except Exception as exc:   # schedule display must never break telemetry
        schedule = dict(error=f'{type(exc).__name__}: {exc}'[:200])
    for w in workers:
        if w['service'] in schedule:
            w['next_evaluation'] = schedule[w['service']]
    from app.core.runtime_guard import runtime_summary
    try:
        runtime = runtime_summary()
    except (OSError, sqlite3.Error, *TELEMETRY_ERRORS) as exc:
        runtime = dict(error=f'runtime monitor unavailable: {type(exc).__name__}: {exc}')
    return dict(at=now, counts=counts, workers=workers, books=books, benchmark=bench, schedule=schedule,
                ledger_errors=ledger_errors, runtime=runtime, swing_comparisons=comparisons,
                system=dict(cpu_pct=psutil.cpu_percent(interval=None), ram_pct=vm.percent,
                            ram_used_gib=round(vm.used / 2**30, 2), load=os.getloadavg()),
                note='Virtual books are independent and are never aggregated into available capital.')
