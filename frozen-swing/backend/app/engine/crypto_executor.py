"""Long-only USD paper execution with a transactional fill ledger."""
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from sqlalchemy import select, text

from app.config import settings
from app.engine.entry_protection import observe
from app.engine.quote_safety import fresh
from app.data.market_stream import crypto_stream
from app.data.kraken_provider import KRAKEN_SYMBOLS, kraken_client
from app.models.crypto_fill import CryptoFill
from app.models.crypto_portfolio import CryptoPortfolio
from app.models.crypto_position import CryptoPosition

MAX_POSITIONS = 5
CENT = Decimal('0.01')
STALE_THRESHOLD_S = 60


def money(value):
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def dec(value):
    return Decimal(str(value))


def basis(position):
    return money(dec(position.quantity) * dec(position.average_price) + dec(position.entry_transaction_cost))


class CryptoTransactionError(Exception):
    def __init__(self, message, status_code=400):
        self.message, self.status_code = message, status_code
        super().__init__(message)


class CryptoExecutor:
    async def execute(self, db, *, symbol, side, quantity, is_autonomous=False,
                      expected_return=None, request_id=None, exit_guard=None):
        if symbol not in KRAKEN_SYMBOLS or side not in ('buy', 'sell'):
            raise CryptoTransactionError('Invalid symbol or side')
        try:
            qty = dec(quantity)
            if not qty.is_finite() or not 0 < qty <= 10**10 or qty != qty.quantize(Decimal('0.00000001')):
                raise ValueError
        except (InvalidOperation, ValueError) as exc:
            raise CryptoTransactionError('Quantity must be positive with at most eight decimal places') from exc
        if exit_guard is not None:
            tick = crypto_stream.latest.get(symbol)
            quote = tick.to_dict() if tick and fresh(tick.exchange_ts, STALE_THRESHOLD_S) else None
        else:
            quote = await kraken_client.get_quote(symbol)
        try:
            await db.execute(text('BEGIN IMMEDIATE'))
            pf = (await db.scalars(select(CryptoPortfolio).where(CryptoPortfolio.is_active.is_(True)))).one_or_none()
            if pf is None:
                pf = CryptoPortfolio(initial_capital=1000, cash_balance=1000)
                db.add(pf)
                await db.flush()
            if request_id:
                previous = (await db.scalars(select(CryptoFill).filter_by(portfolio_id=pf.id, request_id=request_id))).one_or_none()
                if previous:
                    if (previous.symbol, previous.side, dec(previous.quantity)) != (symbol, side, qty):
                        raise CryptoTransactionError('Request ID already used for another order', 409)
                    payload = previous.payload()
                    await db.rollback()
                    return dict(payload, success=True, message='Already executed')
            try:
                bid, ask = dec(quote['bid']), dec(quote['ask'])
                if exit_guard is not None and kraken_client.is_symbol_stale(symbol):
                    raise ValueError
                stamp = datetime.fromisoformat(quote['timestamp'])
                if not (bid.is_finite() and ask.is_finite() and 0 < bid <= ask and
                        -2 <= (datetime.now(timezone.utc) - stamp).total_seconds() <= STALE_THRESHOLD_S):
                    raise ValueError
            except (TypeError, KeyError, InvalidOperation, ValueError) as exc:
                raise CryptoTransactionError(f'Missing, invalid or stale quote for {symbol}') from exc
            if is_autonomous and exit_guard is None:
                from app.engine.scheduler import scheduler
                if not scheduler.crypto_autonomous_enabled:
                    raise CryptoTransactionError('Autonomous crypto execution is disabled')
            fee_rate = dec(settings.KRAKEN_TAKER_RATE)
            slip = dec(settings.KRAKEN_SLIPPAGE_PERCENT) / 100
            if is_autonomous and side == 'buy':
                hurdle = ask * (1 + slip) * (1 + fee_rate) / (bid * (1 - slip) * (1 - fee_rate)) - 1
                try:
                    edge = dec(expected_return)
                except (InvalidOperation, ValueError):
                    edge = Decimal('NaN')
                if not edge.is_finite() or edge <= hurdle:
                    raise CryptoTransactionError('Autonomous entry lacks expected edge above spread and round-trip fees')
            positions = list(await db.scalars(select(CryptoPosition).filter_by(portfolio_id=pf.id)))
            position = next((p for p in positions if p.symbol == symbol), None)
            price = ask * (1 + slip) if side == 'buy' else bid * (1 - slip)
            if exit_guard is not None and (side != 'sell' or not position or not exit_guard(position, bid)):
                raise CryptoTransactionError('Risk exit no longer applicable', 409)
            notional = money(qty * price)
            if notional <= 0:
                raise CryptoTransactionError('Order notional below one cent')
            fee = money(notional * fee_rate)
            cash = dec(pf.cash_balance)
            pnl = None
            if side == 'buy':
                reason = await observe(db, 'crypto', pf, positions)
                if reason:
                    await db.commit()  # Persist the latch without recording a rejected fill.
                    raise CryptoTransactionError(reason, 409)
                if position:
                    raise CryptoTransactionError(f'Already holding {symbol}', 409)
                if len(positions) >= MAX_POSITIONS or notional + fee > cash:
                    raise CryptoTransactionError('Position or cash limit exceeded')
                pf.cash_balance = float(money(cash - notional - fee))
                pf.total_entry_costs = float(money(dec(pf.total_entry_costs) + fee))
                position = CryptoPosition(portfolio_id=pf.id, symbol=symbol, quantity=float(qty),
                                          average_price=float(price), entry_transaction_cost=float(fee))
                db.add(position)
                positions.append(position)
            else:
                if not position or qty > dec(position.quantity):
                    raise CryptoTransactionError('Sell exceeds available holdings', 409)
                old_basis = basis(position)
                old_qty = dec(position.quantity)
                remaining = old_qty - qty
                pf.cash_balance = float(money(cash + notional - fee))
                pf.total_exit_costs = float(money(dec(pf.total_exit_costs) + fee))
                pf.total_trades += 1  # Preserve legacy completed-exit counter semantics.
                if remaining:
                    position.quantity = float(remaining)
                    position.entry_transaction_cost = float(money(dec(position.entry_transaction_cost) * remaining / old_qty))
                else:
                    await db.delete(position)
                    positions.remove(position)
                pnl = money(notional - fee - old_basis + (basis(position) if remaining else 0))
                pf.realized_pnl = float(money(dec(pf.realized_pnl) + pnl))
            if position in positions:
                position.current_price = float(bid)
                position.market_value = float(money(dec(position.quantity) * bid))
                position.unrealized_pnl = float(money(dec(position.market_value) - basis(position)))
                position.unrealized_pnl_percent = float(money(dec(position.unrealized_pnl) / basis(position) * 100)) if basis(position) else 0
            pf.unrealized_pnl = float(money(sum((dec(p.unrealized_pnl) for p in positions), Decimal(0))))
            now = datetime.now(timezone.utc)
            pf.updated_at = now
            fill = CryptoFill(portfolio_id=pf.id, request_id=request_id, symbol=symbol, side=side,
                              origin='autonomous' if is_autonomous else 'manual', quantity=str(qty), price=str(price),
                              fee_cents=int(fee * 100), notional_cents=int(notional * 100),
                              realized_cents=None if pnl is None else int(pnl * 100), quote_timestamp=stamp.isoformat(),
                              quote_source=quote.get('source', 'kraken_rest'), filled_at=now.isoformat())
            db.add(fill)
            await db.flush()
            payload = fill.payload()
            await db.commit()
            return dict(payload, success=True, message='Trade executed')
        except BaseException:
            await db.rollback()
            raise


crypto_executor = CryptoExecutor()
