"""Isolated experimental portfolios. Own SQLite file; never touches the operational DB."""
from __future__ import annotations
import json, sqlite3, time, threading
from decimal import Decimal as D, ROUND_HALF_UP
from app.intel.signal import COSTS, StandardSignal, PROFILES

Q = D("0.00000001")
def q(x): return D(x).quantize(Q, ROUND_HALF_UP)

class ShadowBook:
    def __init__(self, path: str):
        self.db = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self.lock = threading.RLock()
        self.db.executescript("""
        create table if not exists portfolios(name text primary key, market text, capital text, cash text, fees text, realized text, created real);
        create table if not exists positions(name text, symbol text, qty text, entry text, entry_fee text, opened real, stop text, take text, peak text, primary key(name,symbol));
        create table if not exists fills(id integer primary key, name text, symbol text, side text, qty text, price text, fee text, pnl text, reason text, ts real, key text unique);
        create table if not exists shadow_config(name text primary key, profile text, strategy text, enabled integer);
        create table if not exists decisions(id integer primary key, name text, symbol text, ts real, payload text);
        create index if not exists shadow_decisions_name on decisions(name,id);
        create table if not exists promotion(strategy text primary key, status text, note text, ts real);
        """)
    def create(self, name, market, capital):
        with self.lock:
            self.db.execute("insert or ignore into portfolios values(?,?,?,?,?,?,?)", (name, market, str(D(capital)), str(D(capital)), "0", "0", time.time()))
    def configure(self, name, profile, strategy, enabled):
        with self.lock:
            self._p(name)
            self.db.execute("insert or replace into shadow_config values(?,?,?,?)", (name, profile, strategy, int(enabled)))

    def configurations(self, market):
        with self.lock:
            return self.db.execute("""select p.name, coalesce(c.profile,'intraday'),
                coalesce(c.strategy,'momentum'), coalesce(c.enabled,0)
                from portfolios p left join shadow_config c on c.name=p.name where p.market=? order by p.name""", (market,)).fetchall()

    def record_decision(self, name, decision):
        with self.lock:
            self.db.execute('insert into decisions(name,symbol,ts,payload) values(?,?,?,?)',
                            (name, decision['symbol'], decision['created_at'], json.dumps(decision, allow_nan=False)))
            self.db.execute('delete from decisions where name=? and id <= coalesce((select id from decisions where name=? order by id desc limit 1 offset 1000),0)', (name, name))

    def decisions(self, name):
        with self.lock:
            return [json.loads(row[0]) for row in self.db.execute(
                'select payload from decisions where name=? order by id desc limit 100', (name,))]

    def fills(self, name):
        with self.lock:
            return [dict(zip(('id','symbol','side','quantity','price','fee','pnl','reason','timestamp'), row))
                    for row in self.db.execute("select id,symbol,side,qty,price,fee,pnl,reason,ts from fills where name=? order by id desc limit 100", (name,))]

    def _p(self, name):
        r = self.db.execute("select market,capital,cash,fees,realized from portfolios where name=?", (name,)).fetchone()
        if not r: raise KeyError(name)
        return r[0], D(r[1]), D(r[2]), D(r[3]), D(r[4])
    def open_positions(self, name):
        return {r[0]: dict(qty=D(r[1]), entry=D(r[2]), fee=D(r[3]), opened=r[4], stop=D(r[5]) if r[5] else None, take=D(r[6]) if r[6] else None, peak=D(r[7])) for r in self.db.execute("select symbol,qty,entry,entry_fee,opened,stop,take,peak from positions where name=?", (name,))}
    def _fill_price(self, market, side, px, *, full_nse_cost=False):
        if full_nse_cost:
            from app.config import settings
            s = D(str(settings.NSE_SLIPPAGE_PERCENT)) / 100
            rounding = 'ROUND_UP' if side == 'BUY' else 'ROUND_DOWN'
            return (px * (1 + s if side == 'BUY' else 1 - s)).quantize(D('.01'), rounding=rounding)
        s = D(str(COSTS[market]["slip_side"]))
        return px * (1 + s) if side == "BUY" else px * (1 - s)

    def _fee(self, market, side, notional, full_nse_cost):
        if full_nse_cost:
            from app.intel.rotation import fee
            return fee(notional, side)
        return q(notional * D(str(COSTS[market]['fee_side'])))

    def buy(self, name, sig: StandardSignal, price, key, max_pos=5, alloc=D("0.2"), profile="intraday", now=None,
            *, max_qty=None, stop_pct=None):
        """Idempotent via key. Fills at sig-time price + slippage; fee on notional."""
        now = now or time.time()
        with self.lock:
            if self.db.execute("select 1 from fills where key=?", (key,)).fetchone(): return "duplicate"
            if sig.action != "BUY" or sig.expired(now): return "rejected:not_actionable"
            market, cap, cash, fees, real = self._p(name); pos = self.open_positions(name)
            if sig.symbol in pos: return "rejected:already_held"
            if len(pos) >= max_pos: return "rejected:max_positions"
            full_cost = name.startswith('marketwide-nse-v2-rotation-')
            fp = q(self._fill_price(market, "BUY", D(str(price)), full_nse_cost=full_cost)); fr = D(str(COSTS[market]["fee_side"]))
            if fp <= 0: return 'rejected:invalid_price'
            budget = min(cash, cap * alloc); qty = q(budget / (fp * (1 + fr)))
            if market == "nse": qty = qty.to_integral_value(rounding="ROUND_DOWN")
            if max_qty is not None:
                # NSE v2 ranked the exact whole-share size: fixed fees mean a
                # smaller fill can invalidate its edge. Reject rather than resize.
                qty = D(max_qty) if full_cost else min(qty, D(max_qty))
            fee = self._fee(market, 'BUY', qty * fp, full_cost)
            if qty <= 0 or qty * fp + fee > (budget if full_cost else cash): return "rejected:insufficient_cash"
            cost = qty * fp + fee
            pr = PROFILES[profile]
            stop = pr['stop_pct'] if stop_pct is None else stop_pct
            take = D(str(1 + pr['take_pct']))
            if full_cost:
                bid = (fp * take).quantize(D('.01'), rounding='ROUND_UP')
                for _ in range(32):
                    net_fill = self._fill_price(market, 'SELL', bid, full_nse_cost=True) * qty
                    deficiency = cost * take - net_fill + self._fee(market, 'SELL', net_fill, True)
                    if deficiency <= 0:
                        break
                    bid += max(D('.01'), (deficiency/qty).quantize(D('.01'), rounding='ROUND_UP'))
                else:
                    return 'rejected:unpriceable_target'
                take = bid / fp
            elif name.startswith('marketwide-'):
                # The trigger is a bid; entry is already a slipped ask. Include both fees
                # and sell slippage, then set the profile target on NET capital return.
                slip = D(str(COSTS[market]['slip_side']))
                take *= (1 + fr) / ((1 - fr) * (1 - slip))
            self.db.execute('savepoint shadow_fill')
            try:
                self.db.execute("update portfolios set cash=?,fees=? where name=?", (str(q(cash - cost)), str(fees + fee), name))
                self.db.execute("insert into positions values(?,?,?,?,?,?,?,?,?)", (name, sig.symbol, str(qty), str(fp), str(fee), now, str(q(fp * D(str(1 - stop)))), str((fp * take).quantize(Q, rounding='ROUND_UP')), str(fp)))
                self.db.execute("insert into fills(name,symbol,side,qty,price,fee,pnl,reason,ts,key) values(?,?,?,?,?,?,?,?,?,?)", (name, sig.symbol, "BUY", str(qty), str(fp), str(fee), None, sig.strategy, now, key))
                self.db.execute('release shadow_fill')
            except Exception:
                self.db.execute('rollback to shadow_fill')
                self.db.execute('release shadow_fill')
                raise
            return "filled"
    def sell(self, name, symbol, price, key, reason, now=None):
        now = now or time.time()
        with self.lock:
            if self.db.execute("select 1 from fills where key=?", (key,)).fetchone(): return "duplicate"
            market, cap, cash, fees, real = self._p(name); pos = self.open_positions(name).get(symbol)
            if not pos: return "rejected:no_position"
            full_cost = name.startswith('marketwide-nse-v2-rotation-')
            fp = q(self._fill_price(market, "SELL", D(str(price)), full_nse_cost=full_cost))
            if fp <= 0: return 'rejected:invalid_price'
            fee = self._fee(market, 'SELL', pos['qty'] * fp, full_cost)
            proceeds = pos["qty"] * fp - fee; pnl = q(proceeds - (pos["qty"] * pos["entry"] + pos["fee"]))
            self.db.execute('savepoint shadow_fill')
            try:
                self.db.execute("update portfolios set cash=?,fees=?,realized=? where name=?", (str(q(cash + proceeds)), str(fees + fee), str(real + pnl), name))
                self.db.execute("delete from positions where name=? and symbol=?", (name, symbol))
                self.db.execute("insert into fills(name,symbol,side,qty,price,fee,pnl,reason,ts,key) values(?,?,?,?,?,?,?,?,?,?)", (name, symbol, "SELL", str(pos["qty"]), str(fp), str(fee), str(pnl), reason, now, key))
                self.db.execute('release shadow_fill')
            except Exception:
                self.db.execute('rollback to shadow_fill')
                self.db.execute('release shadow_fill')
                raise
            return "filled"
    def rotate_nse(self, name, incumbent, bid, sig, ask, key, *, now, max_pos, alloc, max_qty, stop_pct):
        """Both legs in a single transaction; a rejected buy preserves the incumbent."""
        if not name.startswith('marketwide-nse-v2-rotation-'):
            return 'rejected:not_rotation_book'
        with self.lock:
            self.db.execute('savepoint shadow_rotation')
            committed = False
            try:
                result = self.sell(name, incumbent, bid, key + ':sell', 'capital_rotation', now)
                if result != 'filled':
                    return result
                result = self.buy(name, sig, ask, key + ':buy', max_pos=max_pos, alloc=alloc,
                                  now=now, max_qty=max_qty, stop_pct=stop_pct)
                committed = result == 'filled'
                return 'rotated' if committed else result
            finally:
                if not committed:
                    self.db.execute('rollback to shadow_rotation')
                self.db.execute('release shadow_rotation')

    def check_exits(self, name, prices: dict, profile="intraday", now=None, max_age_s=120, price_ts: dict | None = None):
        """Continuous risk evaluation: stop, take, trailing, max hold. Rejects stale prices."""
        now = now or time.time(); out = []
        for sym, p in list(self.open_positions(name).items()):
            if sym not in prices: continue
            if price_ts and now - price_ts.get(sym, 0) > max_age_s: out.append((sym, "stale_price_skipped")); continue
            px = D(str(prices[sym])); pr = PROFILES[profile]
            if px > p["peak"]: self.db.execute("update positions set peak=? where name=? and symbol=?", (str(px), name, sym)); p["peak"] = px
            reason = None
            if p["stop"] and px <= p["stop"]: reason = "stop_loss"
            elif p["take"] and px >= p["take"]: reason = "take_profit"
            elif px <= p["peak"] * D(str(1 - pr["stop_pct"])) and p["peak"] > p["entry"] * D("1.005"): reason = "trailing_stop"
            elif now - p["opened"] > pr["max_hold_s"]: reason = "max_hold"
            if reason: out.append((sym, self.sell(name, sym, px, f"{name}:{sym}:{reason}:{p['opened']}", reason, now)))
        return out
    def summary(self, name, prices: dict):
        market, cap, cash, fees, real = self._p(name); pos = self.open_positions(name)
        mv = sum((p["qty"] * D(str(prices.get(s, p["entry"]))) for s, p in pos.items()), D(0))
        cost_basis = sum((p["qty"] * p["entry"] + p["fee"] for p in pos.values()), D(0))
        eq = cash + mv; unreal = mv - cost_basis
        sells = [D(r[0]) for r in self.db.execute("select pnl from fills where name=? and side='SELL'", (name,))]
        w = [x for x in sells if x > 0]; l = [-x for x in sells if x < 0]
        return dict(name=name, market=market, capital=str(cap), cash=str(cash), market_value=str(mv), equity=str(eq), fees=str(fees),
                    realized=str(real), unrealized=str(unreal), net_pnl=str(eq - cap), trades=len(sells),
                    win_rate=float(len(w) / len(sells)) if sells else None, profit_factor=float(sum(w) / sum(l)) if l else None,
                    open_positions=len(pos))
    # ---- promotion (manual only; gated on evidence) ----
    def request_promotion(self, strategy, evidence: dict):
        """Never automatic: requires >=30 closed forward trades, PF>1.2, net>0, and explicit confirm elsewhere."""
        ok = evidence.get("trades", 0) >= 30 and (evidence.get("profit_factor") or 0) > 1.2 and float(evidence.get("net_pnl", 0)) > 0
        note = "eligible_for_manual_review" if ok else "insufficient_validation"
        with self.lock: self.db.execute("insert or replace into promotion values(?,?,?,?)", (strategy, "candidate" if ok else "experimental", note, time.time()))
        return {"strategy": strategy, "status": "candidate" if ok else "experimental", "note": note}
    def promote(self, strategy, confirm: bool):
        r = self.db.execute("select status from promotion where strategy=?", (strategy,)).fetchone()
        if not confirm or not r or r[0] != "candidate": return {"strategy": strategy, "status": r[0] if r else "experimental", "promoted": False}
        self.db.execute("update promotion set status='promoted',ts=? where strategy=?", (time.time(), strategy))
        return {"strategy": strategy, "status": "promoted", "promoted": True}
