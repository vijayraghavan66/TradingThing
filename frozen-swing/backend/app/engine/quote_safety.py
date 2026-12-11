"""Fail closed on unknown/stale exchange times; never substitute receipt time."""
from datetime import datetime
from math import isfinite
import time


def exchange_epoch(value):
    try:
        if isinstance(value, bool):
            return None
        try:
            stamp = float(value)
            if stamp >= 1e11:
                stamp /= 1000
        except (ValueError, TypeError):
            parsed = datetime.fromisoformat(value)
            if parsed.tzinfo is None:
                return None
            stamp = parsed.timestamp()
        return stamp if isfinite(stamp) and stamp > 0 else None
    except (ValueError, TypeError, OverflowError):
        return None


def fresh(stamp, max_age, now=None):
    epoch = exchange_epoch(stamp)
    return epoch is not None and -2 <= (time.time() if now is None else now) - epoch <= max_age
