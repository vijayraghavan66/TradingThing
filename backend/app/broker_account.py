"""Strict, read-only projections of official broker snapshots. No simulated broker fills."""
from collections import defaultdict
from decimal import Decimal, InvalidOperation

from app.broker import BrokerError


def money(value):
    try:
        amount = Decimal(str(value))
        if amount.is_finite() and abs(amount) <= 10**15:
            return amount
    except (InvalidOperation, ValueError):
        pass
    raise BrokerError('invalid_broker_amount')


def cash_summary(data):
    try:
        available = data['available_to_trade']
        cash = available['cash_available_to_trade']
        return {'currency': 'INR', 'cash_available_to_trade': str(money(cash['total'])),
                'broker_buying_power_including_pledge': str(money(available['total'])),
                'cash_margin_used': str(money(cash['margin_used']['total'])),
                'pledge_margin_provided': str(money(available['pledge_available_to_trade']['margin_from_pledge']['total']))}
    except (KeyError, TypeError):
        raise BrokerError('invalid_broker_cash_snapshot') from None


def quantity(value, *, positive=False):
    qty = money(value)
    if qty != qty.to_integral_value() or qty < int(positive) or qty > 2**31 - 1:
        raise BrokerError('invalid_broker_quantity')
    return int(qty)


def identifier(row, name):
    value = row.get(name)
    if not isinstance(value, str) or not value or len(value) > 128:
        raise BrokerError('invalid_broker_record_identifier')
    return value


def reconcile_day(orders, trades):
    """Join same-day order and trade snapshots; mismatches stay explicitly unresolved.

    A non-atomic snapshot may race a fill. No mismatch is grounds to replay an order.
    A cancelled order can have verified partial executions.
    """
    if not isinstance(orders, list) or not isinstance(trades, list):
        raise BrokerError('invalid_broker_order_snapshot')
    if any(not isinstance(r, dict) for r in orders + trades):
        raise BrokerError('invalid_broker_order_snapshot')
    executions = defaultdict(dict)
    for trade in trades:
        oid = identifier(trade, 'order_id')
        tid = identifier(trade, 'trade_id')
        price = money(trade.get('average_price'))
        if price <= 0:
            raise BrokerError('invalid_broker_fill_price')
        leg = (quantity(trade.get('quantity'), positive=True), price)
        if tid in executions[oid] and executions[oid][tid] != leg:
            raise BrokerError('conflicting_broker_execution')
        executions[oid][tid] = leg
    seen = set()
    items = []
    for order in orders:
        oid = identifier(order, 'order_id')
        if oid in seen:
            raise BrokerError('duplicate_broker_order')
        seen.add(oid)
        qty = quantity(order.get('quantity'), positive=True)
        reported = quantity(order.get('filled_quantity'))
        legs = executions[oid]
        confirmed = sum(size for size, _ in legs.values())
        status = identifier(order, 'status').lower()
        matches = (reported == confirmed <= qty and (status != 'complete' or confirmed == qty)
                   and (status != 'rejected' or confirmed == 0))
        items.append({'order_id': oid, 'instrument': order.get('instrument_token'),
                      'broker_status': status, 'quantity': qty, 'reported_filled_quantity': reported,
                      'trade_book_quantity': confirmed, 'trade_count': len(legs),
                      'trade_book_notional': str(sum((size * price for size, price in legs.values()), Decimal(0))),
                      'reconciliation': ('matched' if matches else 'unresolved'),
                      'partially_executed': 0 < confirmed < qty})
    unmatched = sorted(set(executions) - seen)
    return {'scope': 'current_broker_day', 'orders': items,
            'unmatched_trade_order_ids': unmatched,
            'consistent': not unmatched and all(i['reconciliation'] == 'matched' for i in items)}
