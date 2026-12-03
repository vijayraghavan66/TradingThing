"""Crypto paper-trading API — isolated from equities."""

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

from app.models.base import AsyncSessionLocal, get_db
from app.models.crypto_portfolio import CryptoPortfolio
from app.models.crypto_position import CryptoPosition
from app.data.kraken_provider import kraken_client, DISPLAY_SYMBOLS
from app.engine.crypto_executor import crypto_executor, CryptoTransactionError

router = APIRouter(tags=["Crypto"])


async def _db():
    async with AsyncSessionLocal() as s:
        yield s


@router.get("/portfolio")
async def crypto_portfolio():
    async with AsyncSessionLocal() as db:
        result = await db.execute(select(CryptoPortfolio).where(CryptoPortfolio.is_active == True))
        pf = result.scalars().one_or_none()
        if not pf:
            pf = CryptoPortfolio(initial_capital=1000.0, cash_balance=1000.0)
            db.add(pf)
            await db.commit()
            await db.refresh(pf)

        result = await db.execute(select(CryptoPosition).where(CryptoPosition.portfolio_id == pf.id))
        positions = list(result.scalars().all())

        total_mv = round(sum(p.quantity * p.current_price for p in positions), 2)
        total_unreal = round(sum(p.unrealized_pnl for p in positions), 2)
        pf._cached_market_value = total_mv
        pf._cached_unrealized = total_unreal

        return {
            "portfolio": {
                "id": pf.id,
                "initial_capital": pf.initial_capital,
                "cash_balance": round(pf.cash_balance, 2),
                "total_equity": round(pf.total_equity(), 2),
                "realized_pnl": round(pf.realized_pnl, 2),
                "unrealized_pnl": round(total_unreal, 2),
                "net_pnl": round(pf.net_pnl(), 2),
                "return_pct": pf.return_percent(),
                "total_trades": pf.total_trades,
                "total_entry_costs": round(pf.total_entry_costs, 2),
                "total_exit_costs": round(pf.total_exit_costs, 2),
            },
            "positions": [
                {
                    "id": p.id,
                    "symbol": p.symbol,
                    "quantity": round(p.quantity, 8),
                    "average_price": round(p.average_price, 2),
                    "entry_transaction_cost": round(p.entry_transaction_cost, 2),
                    "current_price": round(p.current_price, 2),
                    "market_value": round(p.market_value, 2),
                    "cost_basis": round(p.cost_basis(), 2),
                    "unrealized_pnl": round(p.unrealized_pnl, 2),
                    "unrealized_pnl_percent": round(p.unrealized_pnl_percent, 2),
                }
                for p in positions
            ],
        }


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


@router.post("/orders")
async def crypto_order(payload: dict):
    async with AsyncSessionLocal() as db:
        try:
            result = await crypto_executor.execute(
                db=db,
                symbol=payload["symbol"],
                side=payload["side"],
                quantity=float(payload["quantity"]),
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
