"""Crypto paper-trading API — isolated from equities."""

from fastapi import APIRouter, Depends, HTTPException, Query
from decimal import Decimal
from datetime import datetime, timezone
from pydantic import BaseModel, Field
from typing import Literal
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

from app.models.base import AsyncSessionLocal, get_db
from app.models.crypto_portfolio import CryptoPortfolio
from app.models.crypto_position import CryptoPosition
from app.data.kraken_provider import kraken_client, DISPLAY_SYMBOLS
from app.engine.crypto_executor import crypto_executor, CryptoTransactionError, basis, money, dec
from app.models.crypto_fill import CryptoFill

router = APIRouter(tags=["Crypto"])


async def _db():
    async with AsyncSessionLocal() as s:
        yield s


@router.get("/portfolio")
async def crypto_portfolio():
    async with AsyncSessionLocal() as db:
        return await read_crypto_portfolio(db)


async def read_crypto_portfolio(db, create=True):
        result = await db.execute(select(CryptoPortfolio).where(CryptoPortfolio.is_active == True))
        pf = result.scalars().one_or_none()
        if not pf:
            if not create:
                return None
            pf = CryptoPortfolio(initial_capital=1000.0, cash_balance=1000.0)
            db.add(pf)
            await db.commit()
            await db.refresh(pf)

        result = await db.execute(select(CryptoPosition).where(CryptoPosition.portfolio_id == pf.id))
        positions = list(result.scalars().all())

        quotes = await kraken_client.get_quotes([p.symbol for p in positions]) if positions else {}
        rows = []
        mv = unreal = Decimal(0)
        for p in positions:
            quote = quotes.get(p.symbol, {})
            stamp = quote.get("timestamp")
            mark = dec(quote.get("bid", p.current_price))
            try:
                fresh = mark.is_finite() and mark > 0 and -2 <= (datetime.now(timezone.utc) - datetime.fromisoformat(stamp)).total_seconds() <= 60
            except (ValueError, TypeError):
                fresh = False
            if not fresh:
                mark = dec(p.current_price)
                stamp = None
            value = money(dec(p.quantity) * mark)
            cb = basis(p)
            pnl = value - cb
            mv += value
            unreal += pnl
            rows.append(dict(id=p.id, symbol=p.symbol, quantity=p.quantity, average_price=p.average_price,
                             entry_transaction_cost=p.entry_transaction_cost, current_price=float(mark), market_value=float(value),
                             cost_basis=float(cb), unrealized_pnl=float(pnl), side="long",
                             unrealized_pnl_percent=float(money(pnl / cb * 100)) if cb else 0,
                             valuation_timestamp=stamp, valuation_stale=not fresh))
        equity = money(dec(pf.cash_balance) + mv)
        net = equity - dec(pf.initial_capital)
        return {"portfolio": dict(id=pf.id, initial_capital=pf.initial_capital, cash_balance=pf.cash_balance,
                                  total_equity=float(equity), realized_pnl=pf.realized_pnl, unrealized_pnl=float(unreal),
                                  net_pnl=float(net), reconciliation_difference=float(money(net - dec(pf.realized_pnl) - unreal)),
                                  return_pct=float(money(net / dec(pf.initial_capital) * 100)) if pf.initial_capital else 0,
                                  total_trades=pf.total_trades, total_entry_costs=pf.total_entry_costs,
                                  total_exit_costs=pf.total_exit_costs), "positions": rows}


@router.get("/trades")
async def crypto_trades(symbol: str | None = None, limit: int = Query(100, ge=1, le=500), db: AsyncSession = Depends(get_db)):
    stmt = select(CryptoFill).join(CryptoPortfolio).where(CryptoPortfolio.is_active.is_(True))
    if symbol:
        stmt = stmt.where(CryptoFill.symbol == symbol)
    rows = await db.scalars(stmt.order_by(CryptoFill.id.desc()).limit(limit))
    return {"trades": [row.payload() for row in rows], "coverage": "recorded_since_ledger_migration"}


@router.get("/prices")
async def crypto_prices():
    quotes = await kraken_client.get_quotes(DISPLAY_SYMBOLS[:10])
    return {
        "quotes": quotes,
        "source": "kraken",
        "ws_connected": kraken_client.ws_connected,
        "stale": kraken_client.is_stale(),
        "timestamp": list(quotes.values())[0].get("timestamp") if quotes else None,
    }


class CryptoOrder(BaseModel):
    symbol: str
    side: Literal["buy", "sell"]
    quantity: Decimal
    request_id: str | None = Field(default=None, min_length=1, max_length=100)


@router.post("/orders")
async def crypto_order(payload: CryptoOrder):
    async with AsyncSessionLocal() as db:
        try:
            result = await crypto_executor.execute(
                db=db,
                symbol=payload.symbol,
                side=payload.side,
                quantity=payload.quantity, request_id=payload.request_id,
            )
            return result
        except CryptoTransactionError as e:
            raise HTTPException(status_code=e.status_code, detail=e.message)


@router.get("/historical")
async def crypto_historical(symbol: str = "BTC/USD", days: int = 7, interval: int = 1440):
    from datetime import datetime, timedelta, timezone
    end = datetime.now(timezone.utc)
    start = end - timedelta(days=days)
    df = await kraken_client.get_historical(symbol, start, end, interval)
    if df.empty:
        return {"status": "no_data", "symbol": symbol}
    return {
        "status": "ok",
        "symbol": symbol,
        "candles": [
            {"t": str(r["timestamp"]), "o": r["open"], "h": r["high"], "l": r["low"], "c": r["close"], "v": r["volume"]}
            for _, r in df.iterrows()
        ],
    }


@router.post("/ws/connect")
async def crypto_ws_connect(payload: dict = None):
    symbols = (payload or {}).get("symbols", DISPLAY_SYMBOLS[:5])
    ok = await kraken_client.connect_websocket(symbols)
    return {"success": ok, "ws_connected": kraken_client.ws_connected, "message": "WebSocket connected" if ok else "Connection failed"}


@router.get("/ws/status")
async def crypto_ws_status():
    return {
        "ws_connected": kraken_client.ws_connected,
        "stale": kraken_client.ws_stale,
        "message_count": kraken_client.ws_message_count,
    }


@router.get("/auto-trader/status")
async def crypto_auto_trader_status():
    from app.engine.crypto_auto_trader import crypto_auto_trader
    return crypto_auto_trader.get_status()


@router.get("/daily-report")
async def crypto_daily_report():
    from app.engine.crypto_reports import crypto_daily_report
    report = await crypto_daily_report.generate()
    return {"status": "ok", "report": report}
