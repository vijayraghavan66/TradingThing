"""Isolated NSE capacity/rotation experiments, using executable top-of-book quotes."""
from decimal import Decimal as D
from math import floor, isfinite, sqrt
from statistics import pstdev

from app.config import settings
from app.intel.nse_equity_costs import delivery_order

LIMITS = (5, 10, 15, 20)
CAPITAL = D('100000')
# Same portfolio capital and max gross exposure for every lane.
BUFFER = .001
STOP_MIN, STOP_MAX = .01, .035
MAX_HOLD = 6 * 3600


def fee(notional, side):
    return delivery_order(notional, side)


def exits(pos, bid, now):
    if bid <= pos['stop']:
        return 'volatility_stop'
    if bid >= pos['take']:
        return 'net_take_profit'
    distance = 1 - pos['stop'] / pos['entry']
    if pos['peak'] >= (pos['entry'] + pos['take']) / 2 and bid <= pos['peak'] * (1-distance):
        return 'trailing_stop'
    if now - pos['opened'] >= MAX_HOLD:
        return 'time_limit'
    return None


def compare(book, rows, forecasts, now, allow_fills, *, allow_entries=True, max_entry=None):
    """No substitution for stale quotes; compare cash-equivalent alternatives over one horizon."""
    reports = {}
    rows = {s: r for s, r in rows.items()
            if all(map(isfinite, (r.epoch, r.bid, r.ask, r.depth)))
            and 0 <= now - r.epoch <= 15 and 0 < r.bid <= r.ask and r.depth > 0}
    marks = {s: r.bid for s, r in rows.items()}
    for limit in LIMITS:
        name = f'marketwide-nse-v2-rotation-{limit}'
        cap = CAPITAL / limit
        with book.lock:
            held = book.open_positions(name)
            events = []
            for sym, pos in held.items():
                r = rows.get(sym)
                if not r or D(str(r.depth)) < pos['qty'] * D(str(r.bid)):
                    events.append(dict(symbol=sym, action='HOLD', reason='no_fresh_sell_depth'))
                    continue
                bid = D(str(r.bid))
                pos['peak'] = max(pos['peak'], bid)
                reason = exits(pos, bid, now)
                if allow_fills:
                    book.db.execute('update positions set peak=? where name=? and symbol=?', (str(pos['peak']), name, sym))
                if reason:
                    result = book.sell(name, sym, bid, f'{name}:{sym}:{pos["opened"]}:exit', reason, now) if allow_fills else 'observation_only'
                    events.append(dict(symbol=sym, action='SELL', reason=reason, result=result))
            held = book.open_positions(name)
            incumbent_values = []
            for sym, pos in held.items():
                r, outlook = rows.get(sym), forecasts.get(sym)
                if (not r or not outlook or outlook['signal'].expired(now)
                        or not isfinite(outlook['estimate']) or outlook['estimate'] <= -1
                        or D(str(r.depth)) < pos['qty'] * D(str(r.bid))):
                    continue
                bid = D(str(r.bid))
                # Compare total projected cash on the same horizon. Both paths owe
                # an incumbent sell fee, at different prices and times.
                current = pos['qty'] * book._fill_price('nse', 'SELL', bid, full_nse_cost=True)
                anchor = D(str(outlook.get('anchor', r.ask)))
                target_bid = anchor * bid / D(str(r.ask)) * D(str(1 + outlook['estimate'] * .5))
                projected = pos['qty'] * book._fill_price('nse', 'SELL', target_bid, full_nse_cost=True)
                if min(current, projected) <= 0:
                    continue
                hold_advantage = (projected - fee(projected, 'SELL')) - (current - fee(current, 'SELL'))
                incumbent_values.append((hold_advantage, sym, outlook['signal'].horizon_s))
            candidates = []
            for sym, x in forecasts.items():
                if (sym in held or sym not in rows or not isfinite(x['estimate']) or x['estimate'] <= 0
                        or x['signal'].expired(now)):
                    continue
                r = rows[sym]
                slip = D(str(settings.NSE_SLIPPAGE_PERCENT)) / 100
                ask, bid = D(str(r.ask)), D(str(r.bid))
                buy = (ask * (1 + slip)).quantize(D('.01'), rounding='ROUND_UP')
                sell = (bid * (1 - slip)).quantize(D('.01'), rounding='ROUND_DOWN')
                if sell <= 0:
                    continue
                budget = min(cap, D(str(max_entry))) if max_entry is not None else cap
                qty = floor(min(budget, D(str(r.depth))) / buy)
                if qty < 1:
                    continue
                while qty and qty * buy + fee(qty * buy, 'BUY') > budget:
                    qty -= 1
                if not qty:
                    continue
                cost = qty * buy + fee(qty * buy, 'BUY')
                forecast = qty * book._fill_price('nse', 'SELL', D(str(x.get('anchor', r.ask))) * bid / ask
                                                  * D(str(1 + x['estimate'] * .5)), full_nse_cost=True)
                if forecast <= 0:
                    continue
                net = (forecast - fee(forecast, 'SELL')) / cost - 1
                candidates.append(dict(symbol=sym, conservative_net=float(net), quantity=qty, notional=float(cost)))
            candidates.sort(key=lambda x: (-x['conservative_net'], x['symbol']))
            if candidates:
                for candidate in candidates:
                    if candidate['conservative_net'] <= BUFFER:
                        candidate['decision'] = 'below_complete_cost_with_buffer'
                        continue
                    if not allow_entries or (max_entry is not None and book._p(name)[4] <= -D(3000)):
                        candidate['decision'] = 'loss_or_entries_disabled'
                        continue
                    sym = candidate['symbol']
                    sig = forecasts[sym]['signal']
                    if sig.action != 'BUY':
                        candidate['decision'] = 'strategy_entry_gate'
                        continue
                    closes = forecasts[sym]['closes']
                    vol = pstdev(b/a - 1 for a,b in zip(closes, closes[1:]))
                    stop = min(STOP_MAX, max(STOP_MIN, 2 * sqrt(30) * vol))
                    if len(held) >= limit:
                        comparable = [(gain, symbol) for gain, symbol, horizon in incumbent_values
                                      if horizon == sig.horizon_s]
                        if not comparable:
                            candidate['decision'] = 'no_comparable_incumbent'
                            continue
                        hold_advantage, incumbent_symbol = min(comparable)
                        out = rows[incumbent_symbol]
                        alternative = candidate['conservative_net'] * candidate['notional']
                        improvement = alternative - float(hold_advantage)
                        candidate.update(incumbent=incumbent_symbol, rotation_gain_inr=improvement)
                        if improvement <= BUFFER * candidate['notional']:
                            candidate['decision'] = 'keep_incumbent'
                            continue
                        candidate['decision'] = 'rotation_candidate_observe_only'
                        if allow_fills:
                            candidate['decision'] = book.rotate_nse(name, incumbent_symbol, out.bid, sig, rows[sym].ask,
                                f'{name}:{incumbent_symbol}:{sym}:{int(now//60)}', now=now, max_pos=limit,
                                alloc=D(1)/limit, max_qty=candidate['quantity'], stop_pct=stop)
                            if candidate['decision'] == 'rotated':
                                break  # at most one replacement per book and screening cycle
                        continue
                    result = 'observation_only'
                    if allow_fills:
                        result = book.buy(name, forecasts[sym]['signal'], rows[sym].ask, f'{name}:{sym}:{int(now//60)}',
                                          max_pos=limit, alloc=D(1)/limit, now=now, max_qty=candidate['quantity'], stop_pct=stop)
                    candidate.update(decision=result, stop_pct=stop)
                    if result == 'filled':
                        held = book.open_positions(name)
            held = book.open_positions(name)
            executable_marks = {s: marks[s] for s, p in held.items() if s in marks
                                and D(str(rows[s].depth)) >= p['qty'] * D(str(marks[s]))}
            missing = sorted(set(held) - set(executable_marks))
            summary = book.summary(name, executable_marks)
            # Cost basis is not a current price; do not expose fallback as NAV.
            if missing:
                summary.update(market_value=None, equity=None, unrealized=None, net_pnl=None)
            reports[str(limit)] = dict(positions=len(held), valuation_stale=missing,
                                       rankings=candidates, exits=events, **summary)
    return reports
