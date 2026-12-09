"""BSE cash venue validation primitives; not an execution adapter."""
from datetime import datetime, time
from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR
import math
from zoneinfo import ZoneInfo

IST = ZoneInfo('Asia/Kolkata')
REGULAR = ((time(9, 15), time(15, 30)),)
# Upstox /v2/market/holidays, BSE-only entries checked 2026-12-09.
CLOSED_2026 = frozenset('01-15 01-26 03-03 03-26 03-31 04-03 04-14 05-01 05-28 06-26 '
                        '09-14 10-02 10-20 11-10 11-24 12-25'.split())
SPECIAL = {'2026-02-01': REGULAR, '2026-11-08': ((time(14, 20), time(15, 30)),)}


def session_open(epoch):
    local = datetime.fromtimestamp(epoch, IST)
    if local.year != 2026:
        return False
    bounds = SPECIAL.get(local.date().isoformat())
    if bounds is None:
        bounds = REGULAR if local.weekday() < 5 and local.strftime('%m-%d') not in CLOSED_2026 else ()
    return any(start <= local.time() < end for start,end in bounds)


def eligible_listing(record):
    """Collect explicit lot and tick from BSE-native metadata, not its NSE twin."""
    if not isinstance(record, dict):
        return None
    isin = record.get('isin')
    if (record.get('segment') != 'BSE_EQ' or not isinstance(isin, str)
            or not isin.startswith(('INE','INF')) or record.get('instrument_key') != f'BSE_EQ|{isin}'
            or record.get('lot_size') != 1 or record.get('instrument_type') not in ('A','B','E')):
        return None
    raw = record.get('tick_size')
    if type(raw) not in (int,float) or not math.isfinite(raw) or raw <= 0:
        return None
    return record['instrument_key'], record['instrument_type'], Decimal(str(raw))/100


def aligned_price(price, tick, side):
    if side not in ('BUY','SELL') or not price.is_finite() or not tick.is_finite() or min(price,tick) <= 0:
        raise ValueError('Invalid BSE price, tick or side')
    units = (price/tick).to_integral_value(rounding=ROUND_CEILING if side=='BUY' else ROUND_FLOOR)
    return units*tick
