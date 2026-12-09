"""Isolated NSE capacity/rotation experiments, using executable top-of-book quotes."""
from decimal import Decimal as D
from math import floor, sqrt
from statistics import pstdev

from app.config import settings
from app.engine.execution import OrderExecutor
from app.models.order import OrderSide

LIMITS = (5, 10, 15, 20)
CAPITAL = D('100000')
# Same portfolio capital and max gross exposure for every lane.
BUFFER = .001
STOP_MIN, STOP_MAX = .01, .035
MAX_HOLD = 6 * 3600


def fee(notional, side):
    return D(str(OrderExecutor().calculate_transaction_costs(float(notional), OrderSide[side])))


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


def compare(book, rows, forecasts, now, allow_fills):
    """No substitution for stale quotes; compare cash-equivalent alternatives over one horizon."""
    reports = {}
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
            if not held:
                incumbent = None
            else:
                # Require a fresh forecast on the incumbent, not a default assumption of zero edge.
                estimates = [(forecasts[s]['estimate'], s) for s in held if s in forecasts and s in rows
                             and D(str(rows[s].depth)) >= held[s]['qty'] * D(str(rows[s].bid))]
                incumbent = min(estimates)[1] if estimates else None
            candidates = []
            for sym, x in forecasts.items():
                if sym in held or x['estimate'] <= 0 or sym not in rows:
                    continue
                r = rows[sym]
                slip = D(str(settings.NSE_SLIPPAGE_PERCENT)) / 100
                ask, bid = D(str(r.ask)), D(str(r.bid))
                buy = (ask * (1 + slip)).quantize(D('.01'), rounding='ROUND_UP')
                sell = (bid * (1 - slip)).quantize(D('.01'), rounding='ROUND_DOWN')
                if sell <= 0:
                    continue
                qty = floor(min(cap, D(str(r.depth))) / buy)
                if qty < 1:
                    continue
                while qty and qty * buy + fee(qty * buy, 'BUY') > cap:
                    qty -= 1
                if not qty:
                    continue
                cost = qty * buy + fee(qty * buy, 'BUY')
                forecast = qty * sell * D(str(1 + x['estimate'] * .5))
                net = (forecast - fee(forecast, 'SELL')) / cost - 1
                candidates.append(dict(symbol=sym, conservative_net=float(net), quantity=qty, notional=float(cost)))
            candidates.sort(key=lambda x: (-x['conservative_net'], x['symbol']))
            if candidates:
                for candidate in candidates:
                    if candidate['conservative_net'] <= BUFFER:
                        candidate['decision'] = 'below_complete_cost_with_buffer'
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
                        if not incumbent:
                            candidate['decision'] = 'no_comparable_incumbent'
                            continue
                        out = rows[incumbent]
                        # Compare absolute expected benefit: different positions can have
                        # different notionals. Unallocated cash has zero expected return.
                        value = held[incumbent]['qty'] * D(str(out.bid))
                        slipped = held[incumbent]['qty'] * book._fill_price('nse', 'SELL', D(str(out.bid)), full_nse_cost=True)
                        rotation_cost = value - slipped + fee(slipped, 'SELL')
                        alternative = candidate['conservative_net'] * candidate['notional']
                        improvement = alternative - max(0, forecasts[incumbent]['estimate']) * float(value) - float(rotation_cost)
                        candidate.update(incumbent=incumbent, rotation_gain_inr=improvement)
                        if improvement <= BUFFER * candidate['notional']:
                            candidate['decision'] = 'keep_incumbent'
                            continue
                        candidate['decision'] = 'rotation_candidate_observe_only'
                        if allow_fills:
                            candidate['decision'] = book.rotate_nse(name, incumbent, out.bid, sig, rows[sym].ask,
                                f'{name}:{incumbent}:{sym}:{int(now//60)}', now=now, max_pos=limit,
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
            reports[str(limit)] = dict(positions=len(held), valuation_stale=sorted(set(held)-set(marks)),
                                       rankings=candidates, exits=events, **book.summary(name, marks))
    return reports
