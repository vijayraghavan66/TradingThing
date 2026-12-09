"""Advisory only. Fixed SELECT against a read-only local learner database."""
from contextlib import closing
import math
from pathlib import Path
import re
import sqlite3
import time

from app.broker import BrokerError


def proposals(path, *, now=None):
    now = time.time() if now is None else now
    try:
        path = Path(path).resolve(strict=True)
        with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True, timeout=1)) as db:
            db.execute('PRAGMA query_only=ON')
            rows = db.execute('''SELECT model, version, symbol, feature_ts, published, expires, anchor, expected
                FROM paper_publications WHERE expires>? AND published BETWEEN ? AND ?
                ORDER BY expected DESC, id DESC LIMIT 50''', (now, now - 900, now)).fetchall()
    except (OSError, sqlite3.Error):
        raise BrokerError('proposal_source_unavailable') from None
    result = []
    for model, version, symbol, feature, published, expiry, anchor, expected in rows:
        if (not isinstance(symbol, str) or not re.fullmatch(r'[A-Z0-9&_.-]{1,30}\.NS', symbol)
                or not all(isinstance(x, (int, float)) and math.isfinite(x) for x in (feature, anchor, expected))
                or anchor <= 0 or expected <= 0):
            continue
        result.append(dict(model=model, version=version, symbol=symbol, expires=expiry,
                           forecast_origin=feature, published=published, reference_price=anchor,
                           gross_expected_return=expected, costs=None, downside=None,
                           actionable=False, reason='advisory_only_no_executable_cost_or_risk_estimate'))
    return result
