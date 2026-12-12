"""Research-only 1-5-session NSE opportunities. Never imported by autonomous workers."""
import argparse
from collections import Counter
from dataclasses import dataclass
from datetime import date
from decimal import Decimal as D, ROUND_DOWN, ROUND_UP
from hashlib import sha256
import json
from pathlib import Path

import numpy as np

from app.intel.nse_equity_costs import delivery_order
from nse_swing_validation import GROUPS, read_archive, scores
from swing_discovery import panel, targets
from weekend_validation import replay as long_replay

CAPITAL = D(100_000)
BUFFER = .002


def sector_map(names):
    lookup = {s + '.NS': str(i) for i, group in enumerate(GROUPS) for s in group.split()}
    return [lookup.get(s) for s in names]


def centered_scores(raw, sectors):
    result = np.full_like(raw, np.nan)
    for sector in set(sectors) - {None}:
        columns = [j for j, value in enumerate(sectors) if value == sector]
        if len(columns) >= 2:
            values = raw[:, columns]
            valid = np.isfinite(values).sum(axis=1)
            mean = np.divide(np.nansum(values, axis=1), valid,
                             out=np.full(len(values), np.nan), where=valid > 0)
            result[:, columns] = values - mean[:, None]
    return result


def prepare(prices, actions):
    c = prices['c']
    returns = c.pct_change(fill_method=None)
    move5 = c.pct_change(5, fill_method=None)
    vol = returns.rolling(21).std().replace(0, np.nan)
    persistent = ((move5 > 0) & (c.pct_change(21, fill_method=None) > 0)
                  & (c > c.rolling(20).mean()) & (returns.gt(0).rolling(5).sum() >= 3))
    raw_score = (move5 / vol).to_numpy()
    sectors = sector_map(list(c.columns))
    neutral = centered_scores(raw_score, sectors)
    valid = persistent.to_numpy()
    trend = np.where(valid, raw_score, np.nan)
    neutral = np.where(valid & (neutral > 0), neutral, np.nan)
    for j, symbol in enumerate(c.columns):
        for event in actions[symbol]['events']:
            at = c.index.searchsorted(date.fromisoformat(event['date']))
            trend[at:at + 63, j] = neutral[at:at + 63, j] = np.nan
    correlations = np.full((len(c), len(c.columns), len(c.columns)), np.nan)
    for i in range(63, len(c)):
        correlations[i] = returns.iloc[i - 62:i + 1].corr().to_numpy()
    return dict(names=list(c.columns), sectors=sectors, momentum5=move5.to_numpy(),
                vol=vol.to_numpy(), persistent=valid, correlations=correlations,
                signals={'persistence': trend, 'sector_neutral': neutral,
                         'correlation': trend, 'rotation': trend})


def terms(qty, price, buy, bp):
    friction = D(bp) / 20_000
    px = (D(str(price)) * (1 + friction if buy else 1 - friction)).quantize(
        D('.01'), rounding=ROUND_UP if buy else ROUND_DOWN)
    gross = qty * px
    return px, gross, delivery_order(gross, 'BUY' if buy else 'SELL')


def estimate(budget, price, bp):
    px, _, _ = terms(1, price, True, bp)
    qty = int(max(D(0), budget - delivery_order(budget, 'BUY') - D('.01')) / px)
    if qty <= 0:
        return 0, None
    _, buy, buy_fee = terms(qty, price, True, bp)
    _, sell, sell_fee = terms(qty, price, False, bp)
    return qty, float((buy + buy_fee) / (sell - sell_fee) - 1) if sell > sell_fee else None


def select(ranked, sectors, correlation, mode):
    chosen, rejected = [], Counter()
    for j in ranked:
        if mode in ('sector_neutral', 'correlation'):
            if sectors[j] is None:
                rejected['unclassified_sector'] += 1
                continue
            if any(sectors[j] == sectors[k] for k in chosen):
                rejected['sector_cap'] += 1
                continue
        if mode == 'correlation' and any(
                not np.isfinite(correlation[j, k]) or correlation[j, k] > .70 for k in chosen):
            rejected['correlation_cap_or_missing_history'] += 1
            continue
        chosen.append(j)
        if len(chosen) == 5:
            break
    return chosen, rejected


def rotation_allowed(new_move, old_move, qty, old_price, budget, new_price, bp):
    new_qty, _ = estimate(budget, new_price, bp)
    if not new_qty:
        return False
    _, _, sell_fee = terms(qty, old_price, False, bp)
    _, buy, buy_fee = terms(new_qty, new_price, True, bp)
    incremental = float(sell_fee / (qty * D(str(old_price))) + buy_fee / buy) + bp / 10_000
    return new_move - old_move > incremental + BUFFER


@dataclass
class Position:
    qty: int
    basis: D
    opened: int
    allocation_nav: D


def replay(prices, features, first, last, bp, model, hold, cadence, actions):
    if hold not in (1, 3, 5) or cadence not in (1, 5, 20) or not 64 <= first < last < len(prices['o']):
        raise ValueError('Invalid holding period, cadence or chronological window')
    cash, paid, turnover, realized = CAPITAL, D(0), D(0), D(0)
    held, trades, events = {}, [], []
    rejected, reasons = Counter(), Counter()
    evaluations = entries = 0
    marks, invested, sector_peaks = [float(CAPITAL)], [], []
    concentration, pair_correlations = [], []
    opens, closes = prices['o'].to_numpy(), prices['c'].to_numpy()
    signal = features['signals'][model]
    names, sectors = features['names'], features['sectors']

    def liquidate(i, matrix):
        return cash + sum((terms(p.qty, matrix[i, j], False, bp)[1]
                           - terms(p.qty, matrix[i, j], False, bp)[2] for j, p in held.items()), D(0))

    def sell(j, i, reason):
        nonlocal cash, paid, turnover, realized
        p = held.pop(j)
        _, gross, fee = terms(p.qty, opens[i, j], False, bp)
        pnl = gross - fee - p.basis
        cash += gross - fee
        paid += fee
        turnover += gross
        realized += pnl
        trades.append(dict(symbol=names[j], opened=p.opened, closed=i,
                           sector=sectors[j], entry_fraction=float(p.basis / p.allocation_nav),
                           hold_sessions=i - p.opened, pnl=float(pnl), reason=reason))
        reasons[reason] += 1

    for i in range(first, last + 1):
        evaluations += 1
        for j, p in list(held.items()):
            for event in actions[names[j]]['events']:
                if event['date'] == prices['o'].index[i].isoformat():
                    events.append(dict(symbol=names[j], day=event['date'], action=event['name']))
            if i - p.opened >= hold:
                sell(j, i, 'holding_limit')
            elif not features['persistent'][i - 1, j] or not np.isfinite(signal[i - 1, j]):
                sell(j, i, 'completed_close_signal_break')
        if (i - first) % cadence == 0 and i + hold <= last:
            nav = liquidate(i, opens)
            if realized <= -3000 or nav <= CAPITAL - 3000:
                rejected['portfolio_loss_gate'] += 1
            else:
                budget = nav / 5
                forecasts, candidates = {}, []
                for j in range(len(names)):
                    if not np.isfinite(signal[i - 1, j]):
                        continue
                    forecast = float(features['momentum5'][i - 1, j]) * hold / 5
                    _, hurdle = estimate(budget, closes[i - 1, j], bp)
                    if hurdle is None:
                        rejected['whole_share_budget'] += 1
                    elif forecast <= hurdle + BUFFER:
                        rejected['projected_move_below_cost_buffer'] += 1
                    else:
                        forecasts[j] = forecast
                        candidates.append(j)
                ranked = sorted(candidates, key=lambda j: (-signal[i - 1, j], names[j]))
                chosen, skipped = select(ranked, sectors, features['correlations'][i - 1], model)
                rejected.update(skipped)
                for j in list(held):
                    if j in chosen:
                        continue
                    if model == 'rotation':
                        replacement = next((k for k in chosen if k not in held), None)
                        old_move = float(features['momentum5'][i - 1, j]) * hold / 5
                        if replacement is None or not rotation_allowed(
                                forecasts[replacement], old_move, held[j].qty, closes[i - 1, j],
                                budget, closes[i - 1, replacement], bp):
                            rejected['rotation_advantage_below_incremental_cost'] += 1
                            continue
                    sell(j, i, 'rank_rotation')
                if model == 'correlation' and chosen:
                    risk = 1 / features['vol'][i - 1, chosen]
                    weights = dict(zip(chosen, np.minimum(risk / risk.sum(), .25)))
                else:
                    weights = dict.fromkeys(chosen, .20)
                nav = liquidate(i, opens)
                for j in chosen:
                    if j in held or len(held) >= 5:
                        continue
                    if model in ('sector_neutral', 'correlation') and any(
                            sectors[k] == sectors[j] for k in held):
                        rejected['held_sector_cap'] += 1
                        continue
                    if model == 'correlation' and any(
                            not np.isfinite(features['correlations'][i - 1, j, k])
                            or features['correlations'][i - 1, j, k] > .70 for k in held):
                        rejected['held_correlation_cap'] += 1
                        continue
                    available = min(cash, nav * D(str(weights[j])))
                    qty, _ = estimate(available, opens[i, j], bp)
                    if not qty:
                        rejected['execution_whole_share_budget'] += 1
                        continue
                    _, gross, fee = terms(qty, opens[i, j], True, bp)
                    if gross + fee > cash or gross + fee > available:
                        raise AssertionError('Entry exceeds cash or allocation')
                    cash -= gross + fee
                    paid += fee
                    turnover += gross
                    entries += 1
                    held[j] = Position(qty, gross + fee, i, nav)
        elif i + hold > last:
            rejected['purged_incomplete_holding_window'] += 1
        mark = liquidate(i, closes)
        marks.append(float(mark))
        values = {j: float(p.qty * D(str(closes[i, j]))) for j, p in held.items()}
        total = sum(values.values())
        invested.append(total / float(mark))
        by_sector = Counter()
        for j, value in values.items():
            by_sector[sectors[j] or 'unclassified'] += value
        sector_peaks.append(max(by_sector.values(), default=0) / float(mark))
        if total:
            concentration.append(sum((x / total) ** 2 for x in by_sector.values()))
        pairs = [features['correlations'][i - 1, j, k] for j in held for k in held if j < k]
        pair_correlations.extend(float(x) for x in pairs if np.isfinite(x))
    if held or abs(float(cash - CAPITAL) - sum(t['pnl'] for t in trades)) > .00001:
        raise AssertionError('Incomplete liquidation or inconsistent cash accounting')
    return dict(net=float(cash / CAPITAL - 1), pnl=float(realized), fees=float(paid),
                entries=entries, exits=len(trades), daily_evaluations=evaluations,
                turnover=float(turnover / CAPITAL), mean_hold_sessions=float(np.mean(
                    [t['hold_sessions'] for t in trades])) if trades else None,
                max_hold_sessions=max((t['hold_sessions'] for t in trades), default=0),
                drawdown=float(max(1 - np.array(marks) / np.maximum.accumulate(marks))),
                mean_invested=float(np.mean(invested)), peak_sector_nav=float(max(sector_peaks)),
                mean_invested_sector_hhi=float(np.mean(concentration)) if concentration else None,
                mean_pair_correlation=float(np.mean(pair_correlations)) if pair_correlations else None,
                rejections=dict(rejected), exit_reasons=dict(reasons),
                held_action_events=events, trades=trades)


def cases():
    return [(model, hold, cadence) for model in ('persistence', 'sector_neutral', 'correlation')
            for hold in (1, 3, 5) for cadence in (1, 5, 20)] + [
                ('rotation', 3, cadence) for cadence in (1, 5, 20)]


def study(raw):
    daily = read_archive(raw)
    results = {}
    for universe, symbols in [('core', set(raw['core'])),
                              ('expansion', set(raw['rows']) - set(raw['core'])),
                              ('combined', set(raw['rows']))]:
        p = panel(daily[daily.symbol.isin(symbols)], 'nse')
        features = prepare(p, raw['actions']['covered'])
        trend = targets(p, 'nse')['trend']
        for symbol in trend:
            for event in raw['actions']['covered'][symbol]['events']:
                at = trend.index.searchsorted(date.fromisoformat(event['date']))
                trend.iloc[at:at + 63, trend.columns.get_loc(symbol)] = np.nan
        sector = scores(p, raw['actions'])['sector_relative']
        folds = []
        for first in range(126, len(p['o']) - 41, 63):
            last = min(first + 62, len(p['o']) - 1)
            runs = {}
            for bp in (30, 60):
                runs[bp] = {f'{m}_h{h}_c{c}': replay(
                    p, features, first, last, bp, m, h, c, raw['actions']['covered'])
                    for m, h, c in cases()}
                runs[bp].update({name: long_replay(p, score, first, last, bp, actions=raw['actions']['covered'])
                                 for name, score in [('frozen_trend20', trend),
                                                     ('frozen_sector20', sector), ('passive', None)]})
            prior = float((p['c'].iloc[first - 1] / p['c'].iloc[first - 64] - 1).mean())
            folds.append(dict(first=str(p['o'].index[first]), last=str(p['o'].index[last]),
                              role='chronological_validation' if first >= 378 else 'earlier_diagnostic',
                              prior_63_session_move=prior, runs=runs))
        results[universe] = dict(symbols=len(symbols), unclassified=sum(s is None for s in features['sectors']),
                                 folds=folds)
    return dict(results=results, actual_orders=0, execution_enabled=False,
                forecast='Uncalibrated persistence proxy: previous 5-session return times hold/5. '
                         'It must exceed estimated delivery round-trip friction/fees plus 20 bp.',
                limitations='Retrospective fixed-hypothesis chronological comparison; previously inspected '
                'archive, not untouched confirmation. Sector-centered scores and long-only sector caps are '
                'not a dollar-neutral portfolio. Static sector/roster history, unadjusted corporate actions, '
                'daily-open proxies and no spread/depth verification prevent executable-alpha certification.')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('archive', type=Path)
    args = parser.parse_args()
    data = args.archive.read_bytes()
    result = study(json.loads(data))
    result['archive_sha256'] = sha256(data).hexdigest()
    print(json.dumps(result, allow_nan=False, indent=2))
