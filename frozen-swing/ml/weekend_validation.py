"""Independent daily accounting diagnostic for frozen NSE scores; never an execution owner."""
import argparse
from datetime import date
from decimal import Decimal as D, ROUND_DOWN, ROUND_UP
from hashlib import sha256
import json
from pathlib import Path

import numpy as np

from app.intel.nse_equity_costs import delivery_order
from nse_swing_validation import read_archive, scores
from swing_discovery import panel, targets

CAPITAL = D(100_000)


def replay(prices, signal, first, last, bp, cadence=20, actions=None):
    """Whole shares, cent-rounded adverse opens, actual delivery fees, closed-fold liquidation."""
    cash, paid, turnover, realized = CAPITAL, D(0), D(0), D(0)
    held, exits, holding_days, gross_returns, contaminated = {}, [], [], [], []
    entries = blocked = 0
    names = list(prices['o'].columns)
    opens, closes = prices['o'].to_numpy(), prices['c'].to_numpy()
    matrix = signal.to_numpy() if signal is not None else None
    friction = D(bp) / 20_000
    marks = [float(CAPITAL)]

    def terms(qty, price, buy):
        px = (D(str(price)) * (1 + friction if buy else 1 - friction)).quantize(
            D('.01'), rounding=ROUND_UP if buy else ROUND_DOWN)
        gross = qty * px
        return gross, delivery_order(gross, 'BUY' if buy else 'SELL')

    def sell(j, i):
        nonlocal cash, paid, turnover, realized
        qty, basis, entry_day, entry_open = held.pop(j)
        gross, fee = terms(qty, opens[i, j], False)
        cash += gross - fee
        paid += fee
        turnover += gross
        realized += gross - fee - basis
        exits.append(float(gross - fee - basis))
        holding_days.append(i - entry_day)
        gross_returns.append(opens[i, j] / entry_open - 1)

    for i in range(first, last + 1):
        day = prices['o'].index[i].isoformat()
        for j in held:
            for event in (actions or {}).get(names[j], {}).get('events', []):
                if event['date'] == day:
                    contaminated.append(dict(symbol=names[j], day=day, action=event['name']))
        if i == last:
            for j in list(held):
                sell(j, i)
        elif (i - first) % cadence == 0 and (matrix is not None or i == first):
            if matrix is None:
                chosen, slots = list(range(len(names))), len(names)
            else:
                ranked = sorted((j for j in range(len(names)) if np.isfinite(matrix[i - 1, j])),
                                key=lambda j: (-matrix[i - 1, j], names[j]))
                retained = [j for j in held if j in ranked[:7]]
                chosen, slots = (retained + [j for j in ranked if j not in retained])[:5], 5
            for j in list(held):
                if j not in chosen:
                    sell(j, i)
            liquidation = cash + sum(
                (terms(p[0], opens[i, j], False)[0] - terms(p[0], opens[i, j], False)[1]
                 for j, p in held.items()), D(0))
            budget = liquidation / slots
            loss_cut = matrix is not None and (realized <= -3000 or liquidation <= CAPITAL - 3000)
            blocked += int(loss_cut)
            for j in chosen:
                if loss_cut:
                    break
                if j in held:
                    continue
                available = min(cash, budget)
                px = (D(str(opens[i, j])) * (1 + friction)).quantize(D('.01'), rounding=ROUND_UP)
                qty = int(max(D(0), available - delivery_order(available, 'BUY') - D('.01')) / px)
                if qty:
                    gross, fee = terms(qty, opens[i, j], True)
                    if gross + fee > cash:
                        raise AssertionError('Sizing exceeded available cash')
                    cash -= gross + fee
                    paid += fee
                    turnover += gross
                    entries += 1
                    held[j] = qty, gross + fee, i, opens[i, j]
        marks.append(float(cash + sum(
            (terms(p[0], closes[i, j], False)[0] - terms(p[0], closes[i, j], False)[1]
             for j, p in held.items()), D(0))))
    if abs(float(cash - CAPITAL) - sum(exits)) > .00001:
        raise AssertionError('Closed-fold cash and realized accounting disagree')
    return dict(net=float(cash / CAPITAL - 1), pnl=float(cash - CAPITAL), fees=float(paid),
                entries=entries, exits=len(exits), turnover=float(turnover / CAPITAL),
                mean_hold_sessions=float(np.mean(holding_days)) if holding_days else None,
                mean_gross_move=float(np.mean(gross_returns)) if gross_returns else None,
                loss_gated_evaluations=blocked,
                drawdown=float(max(1 - np.array(marks) / np.maximum.accumulate(marks))),
                held_action_events=contaminated)


def study(raw):
    daily = read_archive(raw)
    results = {}
    for universe, symbols in [('core', set(raw['core'])),
                              ('expansion', set(raw['rows']) - set(raw['core'])),
                              ('combined', set(raw['rows']))]:
        p = panel(daily[daily.symbol.isin(symbols)], 'nse')
        trend = targets(p, 'nse')['trend']
        for symbol in trend:
            for event in raw['actions']['covered'][symbol]['events']:
                i = trend.index.searchsorted(date.fromisoformat(event['date']))
                trend.iloc[i:i + 63, trend.columns.get_loc(symbol)] = np.nan
        sector = scores(p, raw['actions'])['sector_relative']
        folds = []
        market_returns = p['c'].pct_change(fill_method=None).mean(axis=1)
        for first in range(126, len(p['o']) - 41, 63):
            last = min(first + 62, len(p['o']) - 1)
            prior_move = float((p['c'].iloc[first - 1] / p['c'].iloc[first - 64] - 1).mean())
            vol = float(market_returns.iloc[first - 63:first].std())
            old_vol = float(market_returns.iloc[first - 126:first - 63].std())
            runs = {bp: {
                name: replay(p, matrix, first, last, bp, cadence, raw['actions']['covered'])
                for name, matrix, cadence in [('trend20', trend, 20), ('sector20', sector, 20),
                                              ('trend40', trend, 40), ('sector40', sector, 40),
                                              ('passive', None, 20)]}
                for bp in (30, 60)}
            folds.append(dict(first=str(p['o'].index[first]), last=str(p['o'].index[last]),
                              sessions=last - first + 1, prior_63_session_move=prior_move,
                              regime=('rising' if prior_move > 0 else 'falling') + '/' +
                              ('higher_vol' if vol > old_vol else 'lower_vol'), runs=runs))
        results[universe] = dict(symbols=len(symbols), folds=folds)
    return dict(results=results, independent_accounting=True, untouched_confirmation=False,
                limitations='Fixed present-day rosters/sectors; historical membership and complete adjusted '
                'total-return data unavailable. Held corporate actions are flagged, not adjusted or hidden. '
                'Daily open proxies lack observed spread, depth and five-second execution gates. '
                '40-session cadence is a research-only sensitivity; frozen workers remain at 20.',
                actual_orders=0)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('archive', type=Path)
    args = parser.parse_args()
    data = args.archive.read_bytes()
    result = study(json.loads(data))
    result['archive_sha256'] = sha256(data).hexdigest()
    print(json.dumps(result, allow_nan=False, indent=2))
