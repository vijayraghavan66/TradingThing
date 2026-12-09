"""Durable, explicit-mode order boundary for broker development."""
import hashlib
import json
import re
import sqlite3
from contextlib import contextmanager
from decimal import Decimal
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.broker import BrokerError, Mode


class Order(BaseModel):
    model_config = ConfigDict(extra='forbid')
    instrument_token: str = Field(pattern=r'^NSE_EQ\|INE[A-Z0-9]{9}$')
    transaction_type: Literal['BUY', 'SELL']
    product: Literal['D', 'I']
    quantity: int = Field(strict=True, ge=1, le=100)
    order_type: Literal['MARKET', 'LIMIT', 'SL', 'SL-M']
    price: Decimal = Field(default=Decimal(0), ge=0, le=100000, decimal_places=2)
    trigger_price: Decimal = Field(default=Decimal(0), ge=0, le=100000, decimal_places=2)

    @model_validator(mode='after')
    def check_prices(self):
        if bool(self.price) != (self.order_type in ('LIMIT', 'SL')):
            raise ValueError('invalid limit price for order type')
        if bool(self.trigger_price) != (self.order_type in ('SL', 'SL-M')):
            raise ValueError('invalid trigger price for order type')
        if self.order_type == 'SL' and ((self.transaction_type == 'BUY' and self.price < self.trigger_price)
                                      or (self.transaction_type == 'SELL' and self.price > self.trigger_price)):
            raise ValueError('limit is on the wrong side of the trigger')
        return self

    def payload(self):
        data = self.model_dump()
        data.update(price=float(self.price), trigger_price=float(self.trigger_price),
                    validity='DAY', disclosed_quantity=0, is_amo=False, slice=False)
        return data


class Change(BaseModel):
    model_config = ConfigDict(extra='forbid')
    order_id: str = Field(pattern=r'^[A-Za-z0-9]{1,64}$')


class Modify(Change):
    order: Order


class Gateway:
    def __init__(self, db, broker, *, paper=None):
        self.db = Path(db)
        self.broker = broker
        self.paper = paper
        self.pause_file = self.db.with_name('pause-sandbox-entries')
        with self.connection() as cx:
            cx.executescript('''
                CREATE TABLE IF NOT EXISTS sandbox_events(
                    sequence INTEGER PRIMARY KEY, request_id TEXT NOT NULL,
                    action TEXT NOT NULL, digest TEXT NOT NULL,
                    state TEXT NOT NULL, result TEXT NOT NULL,
                    recorded_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')));
                CREATE INDEX IF NOT EXISTS event_request ON sandbox_events(request_id, sequence);
                CREATE TRIGGER IF NOT EXISTS reject_update BEFORE UPDATE ON sandbox_events
                BEGIN SELECT RAISE(ABORT, 'append only'); END;
                CREATE TRIGGER IF NOT EXISTS reject_delete BEFORE DELETE ON sandbox_events
                BEGIN SELECT RAISE(ABORT, 'append only'); END;
            ''')

    @contextmanager
    def connection(self):
        cx = sqlite3.connect(self.db, timeout=5)
        cx.row_factory = sqlite3.Row
        try:
            with cx:
                yield cx
        finally:
            cx.close()

    @staticmethod
    def result(row):
        return {**dict(row), 'result': json.loads(row['result'])}

    def history(self):
        with self.connection() as cx:
            return [self.result(r) for r in cx.execute('SELECT * FROM sandbox_events ORDER BY sequence DESC LIMIT 100')]

    def execute(self, mode, action, request_id, order):
        if mode is Mode.LIVE:
            raise BrokerError('live_mutations_disabled')
        if mode is Mode.PAPER and self.paper is not None:
            return self.paper(action, request_id, order)
        if mode is not Mode.SANDBOX:
            raise BrokerError('execution_mode_unavailable')
        if not isinstance(request_id, str) or not re.fullmatch(r'[a-f0-9]{24,32}', request_id):
            raise BrokerError('invalid_request_id')
        if action == 'place' and isinstance(order, Order):
            payload = order.payload() | {'tag': request_id[:20]}
        elif action == 'modify' and isinstance(order, Modify):
            payload = order.order.payload()
            payload = {key: payload[key] for key in ('quantity', 'validity', 'price', 'order_type',
                                                     'disclosed_quantity', 'trigger_price')}
            payload['order_id'] = order.order_id
        elif action == 'cancel' and type(order) is Change:
            payload = {'order_id': order.order_id}
        else:
            raise BrokerError('invalid_order_command')
        digest = hashlib.sha256(json.dumps({k: v for k, v in payload.items() if k != 'tag'}, sort_keys=True).encode()).hexdigest()
        with self.connection() as cx:
            cx.execute('BEGIN IMMEDIATE')
            previous = cx.execute('SELECT * FROM sandbox_events WHERE request_id=? ORDER BY sequence DESC LIMIT 1',
                                  (request_id,)).fetchone()
            if previous:
                if previous['action'] != action or previous['digest'] != digest:
                    raise BrokerError('idempotency_conflict')
                return self.result(previous)
            if action != 'cancel' and self.pause_file.exists():
                raise BrokerError('sandbox_entries_paused')
            if action == 'place':
                unresolved = cx.execute('''SELECT 1 FROM sandbox_events e WHERE
                    e.action='place' AND e.digest=? AND e.state IN ('dispatching','unknown')
                    AND NOT EXISTS (SELECT 1 FROM sandbox_events later WHERE later.request_id=e.request_id
                                   AND later.sequence>e.sequence) LIMIT 1''', (digest,)).fetchone()
                if unresolved:
                    raise BrokerError('sandbox_order_unresolved')
            else:
                source = cx.execute('''SELECT 1 FROM sandbox_events, json_each(result, '$.broker_order_ids')
                    WHERE action='place' AND state='acknowledged' AND json_each.value=? LIMIT 1''',
                                    (payload['order_id'],)).fetchone()
                if not source:
                    raise BrokerError('unknown_sandbox_order_id')
                # Do not send a mutation while a previous one has ambiguous outcome.
                pending = cx.execute('''SELECT 1 FROM sandbox_events e WHERE
                    json_extract(e.result, '$.target_order_id')=? AND e.state IN ('dispatching','unknown')
                    AND NOT EXISTS (SELECT 1 FROM sandbox_events later WHERE later.request_id=e.request_id
                                   AND later.sequence>e.sequence) LIMIT 1''', (payload['order_id'],)).fetchone()
                if pending:
                    raise BrokerError('sandbox_mutation_unresolved')
            # Commit before network I/O: crash anywhere after this means no automatic replay.
            cx.execute('INSERT INTO sandbox_events(request_id,action,digest,state,result) VALUES(?,?,?,?,?)',
                       (request_id, action, digest, 'dispatching', json.dumps({'target_order_id': payload.get('order_id'), 'request': payload})))
        try:
            ids = self.broker.sandbox_write(action, payload)
            state, result = 'acknowledged', {'broker_order_ids': ids}
        except BrokerError as exc:
            state, result = ('unknown' if exc.uncertain else 'rejected'), {'reason': str(exc)}
        except Exception:
            state, result = 'unknown', {'reason': 'dispatch_outcome_unknown'}
        result['target_order_id'] = payload.get('order_id')
        with self.connection() as cx:
            cursor = cx.execute('INSERT INTO sandbox_events(request_id,action,digest,state,result) VALUES(?,?,?,?,?)',
                                (request_id, action, digest, state, json.dumps(result)))
            return self.result(cx.execute('SELECT * FROM sandbox_events WHERE sequence=?', (cursor.lastrowid,)).fetchone())
