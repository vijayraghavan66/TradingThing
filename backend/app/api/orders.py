"""Orders API endpoints.

All execution is delegated to TransactionExecutor — a single serialised
pipeline shared by manual REST orders and autonomous trading.
"""

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, StrictInt
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from typing import List, Optional
from datetime import datetime

from app.models.base import get_db
from app.models.order import Order, OrderType, OrderSide, OrderStatus
from app.engine.transaction_executor import transaction_executor, TransactionExecutionError

router = APIRouter()


class CreateOrderRequest(BaseModel):
    symbol: str
    side: str
    quantity: StrictInt
    order_type: str = "market"
    limit_price: Optional[float] = None


# ------------------------------------------------------------------
# POST /orders
# ------------------------------------------------------------------
@router.post("")
async def create_order(
    data: CreateOrderRequest,
    db: AsyncSession = Depends(get_db),
    request_id: Optional[str] = Header(default=None, alias="Idempotency-Key"),
):
    """Create a new order and simulate execution."""
    try:
        result = await transaction_executor.execute(
            db=db,
            symbol=data.symbol.upper(),
            side=data.side.lower(),
            quantity=data.quantity,
            order_type=data.order_type.lower(),
            limit_price=data.limit_price,
            request_id=request_id,
        )
    except TransactionExecutionError as e:
        raise HTTPException(status_code=e.status_code, detail=e.message)

    return result


@router.get("")
async def get_orders(
    status: Optional[str] = None,
    symbol: Optional[str] = None,
    db: AsyncSession = Depends(get_db)
):
    """Get orders with optional filters."""
    query = select(Order)
    if status:
        query = query.where(Order.status == OrderStatus(status))
    if symbol:
        query = query.where(Order.symbol == symbol.upper())
    result = await db.execute(query.order_by(Order.created_at.desc()))
    orders = result.scalars().all()
    return {
        "orders": [
            {
                "id": o.id, "symbol": o.symbol, "side": o.side.value,
                "order_type": o.order_type.value, "quantity": o.quantity,
                "limit_price": o.limit_price, "filled_quantity": o.filled_quantity,
                "average_fill_price": o.average_fill_price,
                "status": o.status.value, "transaction_cost": o.transaction_cost,
                "created_at": o.created_at.isoformat(),
                "filled_at": o.filled_at.isoformat() if o.filled_at else None,
            }
            for o in orders
        ]
    }


@router.get("/{order_id}")
async def get_order(order_id: int, db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(Order).where(Order.id == order_id))
    order = result.scalars().first()
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")
    return {
        "order": {
            "id": order.id, "symbol": order.symbol, "side": order.side.value,
            "order_type": order.order_type.value, "quantity": order.quantity,
            "limit_price": order.limit_price, "filled_quantity": order.filled_quantity,
            "average_fill_price": order.average_fill_price,
            "status": order.status.value, "transaction_cost": order.transaction_cost,
            "reasoning": order.reasoning,
            "created_at": order.created_at.isoformat(),
        }
    }


@router.post("/{order_id}/cancel")
async def cancel_order(order_id: int, db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(Order).where(Order.id == order_id))
    order = result.scalars().first()
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")
    if order.is_complete():
        raise HTTPException(status_code=400, detail="Order already complete")
    order.status = OrderStatus.CANCELLED
    order.updated_at = datetime.utcnow()
    await db.commit()
    return {"message": "Order cancelled", "order_id": order_id}
