"""Durable, cash-only authorization and reservation for the pre-dispatch boundary.

No broker transport is reachable from this module. A reservation is not an order.
"""
from contextlib import closing
from decimal import Decimal
import hashlib
import json
import secrets
import sqlite3
import time

from app.broker import BrokerError
from app.broker_account import money


class Intents:
    def __init__(self, path):
        self.path = path
        with closing(self.connect()) as db, db:
            db.executescript('''
                CREATE TABLE IF NOT EXISTS intents(id TEXT PRIMARY KEY, payload TEXT NOT NULL,
                    digest TEXT NOT NULL UNIQUE, expires REAL NOT NULL);
                CREATE TABLE IF NOT EXISTS events(intent TEXT NOT NULL, kind TEXT NOT NULL,
                    amount TEXT NOT NULL, stamp REAL NOT NULL, PRIMARY KEY(intent,kind));
                CREATE TRIGGER IF NOT EXISTS events_no_update BEFORE UPDATE ON events
                    BEGIN SELECT RAISE(ABORT,'append only'); END;
                CREATE TRIGGER IF NOT EXISTS events_no_delete BEFORE DELETE ON events
                    BEGIN SELECT RAISE(ABORT,'append only'); END;
            ''')

    def connect(self):
        return sqlite3.connect(self.path, timeout=5)

    def draft(self, order):
        payload = json.dumps(order.model_dump(mode='json'), sort_keys=True, separators=(',', ':'))
        digest = hashlib.sha256(payload.encode()).hexdigest()
        now = time.time()
        with closing(self.connect()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT id,expires FROM intents WHERE digest=?', (digest,)).fetchone()
            if row:
                if row[1] <= now:
                    raise BrokerError('identical_intent_requires_review')
                ident, expires = row
            else:
                ident, expires = secrets.token_hex(16), now + 45
                db.execute('INSERT INTO intents VALUES(?,?,?,?)', (ident, payload, digest, expires))
        return {'intent_id': ident, 'digest': digest, 'expires_at': expires,
                'order': json.loads(payload), 'state': 'draft_not_authorized'}

    def record_review(self, ident, digest):
        """Record exact ticket review; explicitly not authorization to dispatch."""
        now = time.time()
        with closing(self.connect()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT digest,expires FROM intents WHERE id=?', (ident,)).fetchone()
            if not row or not secrets.compare_digest(row[0], digest) or row[1] <= now:
                raise BrokerError('intent_expired_or_changed')
            db.execute('INSERT OR IGNORE INTO events VALUES(?,?,?,?)', (ident, 'reviewed_only', '0', now))
        return {'intent_id': ident, 'state': 'reviewed_not_authorized', 'dispatched': False}

    @staticmethod
    def check_cash(order, available, reserved=Decimal(0), *, fees=None):
        # No borrowed funds or short selling. Opening orders are limit buys only.
        if order.product not in ('D', 'I') or order.transaction_type != 'BUY' or order.order_type != 'LIMIT':
            raise BrokerError('unsupported_cash_preflight_order')
        notional = order.price * order.quantity
        if notional > Decimal('10000'):
            raise BrokerError('order_value_limit')
        cash = money(available)
        if notional > cash - reserved:
            raise BrokerError('insufficient_cash')
        if fees is None:
            raise BrokerError('verified_cost_estimate_required')
        fees = money(fees)
        if fees < 0:
            raise BrokerError('invalid_fee_estimate')
        if notional + fees > cash - reserved:
            raise BrokerError('insufficient_cash')
        return notional + fees

    def reserve(self, ident, digest, *, order_type, available, fees):
        """Fixture-tested primitive; do not call from a live route without full risk revalidation.

        A hold survives restart and must not expire on its own: a dispatch could be ambiguous.
        """
        now = time.time()
        with closing(self.connect()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT payload,digest,expires FROM intents WHERE id=?', (ident,)).fetchone()
            if not row or not secrets.compare_digest(row[1], digest) or row[2] <= now:
                raise BrokerError('intent_expired_or_changed')
            if db.execute('SELECT 1 FROM events WHERE intent=?', (ident,)).fetchone():
                raise BrokerError('intent_already_used')
            active = db.execute("""SELECT amount FROM events e WHERE e.kind='reserved'
                AND NOT EXISTS(SELECT 1 FROM events t WHERE t.intent=e.intent AND t.kind='released')""")
            total = sum((money(r[0]) for r in active), Decimal(0))
            hold = self.check_cash(order_type.model_validate_json(row[0]), available, total, fees=fees)
            db.execute('INSERT INTO events VALUES(?,?,?,?)', (ident, 'reserved', str(hold), now))
            return hold
