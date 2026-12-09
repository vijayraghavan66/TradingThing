from decimal import Decimal
import sqlite3

import pytest

from app.broker import BrokerError
from app.broker_account import cash_summary, reconcile_day
from app.broker_gateway import Order
from app.broker_intents import Intents
from app.broker_proposals import proposals
from app import broker_service
from fastapi.testclient import TestClient


def order(price):
    return Order(instrument_token='NSE_EQ|INE002A01018', transaction_type='BUY',
                 product='D', quantity=1, order_type='LIMIT', price=price)


def test_cash_buying_power_kept_separate():
    projection = cash_summary({'available_to_trade': {'total': 99,
        'cash_available_to_trade': {'total': 0, 'margin_used': {'total': 2}},
        'pledge_available_to_trade': {'margin_from_pledge': {'total': 99}}}})
    assert projection['broker_buying_power_including_pledge'] == '99'
    with pytest.raises(BrokerError, match='insufficient_cash'):
        Intents.check_cash(order('1'), projection['cash_available_to_trade'])


def test_reservation_restart_and_exact_payload(tmp_path):
    path = tmp_path / 'intents.sqlite'
    first = Intents(path)
    a, b = first.draft(order('60')), first.draft(order('50'))
    assert first.draft(order('60')) == a
    args = dict(order_type=Order, available='100', fees='1')
    with pytest.raises(BrokerError, match='intent_expired_or_changed'):
        first.reserve(a['intent_id'], b['digest'], **args)
    assert first.reserve(a['intent_id'], a['digest'], **args) == Decimal('61')
    reopened = Intents(path)
    with pytest.raises(BrokerError, match='intent_already_used'):
        reopened.reserve(a['intent_id'], a['digest'], **args)
    with pytest.raises(BrokerError, match='insufficient_cash'):
        reopened.reserve(b['intent_id'], b['digest'], **args)


def test_partial_fill_cancel_and_mismatch():
    orders = [{'order_id': 'a', 'quantity': 4, 'filled_quantity': 2, 'status': 'cancelled'}]
    fill = {'order_id': 'a', 'trade_id': 't1', 'quantity': 2, 'average_price': '10.05'}
    result = reconcile_day(orders, [fill, fill])
    assert result['consistent'] and result['orders'][0]['partially_executed']
    assert result['orders'][0]['trade_book_notional'] == '20.10'
    assert not reconcile_day(orders, [])['consistent']
    assert not reconcile_day([], [fill])['consistent']
    with pytest.raises(BrokerError, match='conflicting_broker_execution'):
        reconcile_day(orders, [fill, dict(fill, quantity=3)])


def test_proposals_exclude_expired_and_stay_advisory(tmp_path):
    path = tmp_path / 'learning.db'
    with sqlite3.connect(path) as db:
        db.execute('CREATE TABLE paper_publications(id,model,version,symbol,feature_ts,published,expires,anchor,expected)')
        db.executemany('INSERT INTO paper_publications VALUES(?,?,?,?,?,?,?,?,?)', [
            (1, 'LightGBM', 'v1', 'TEST.NS', 900, 990, 1100, 50, .01),
            (2, 'CatBoost', 'v1', 'TEST.NS', 900, 990, 999, 50, .99),
            (3, 'Kronos', 'v1', 'TEST.NS', 900, 990, 1100, 50, -.01),
        ])
    result = proposals(path, now=1000)
    assert [x['model'] for x in result] == ['LightGBM']
    assert result[0]['actionable'] is False and result[0]['costs'] is None


def test_review_cannot_dispatch(tmp_path, monkeypatch):
    store = Intents(tmp_path / 'review.sqlite')
    monkeypatch.setattr(broker_service, 'review_store', lambda: store)
    monkeypatch.setattr(broker_service, 'preflight', lambda _: {'accepted': False, 'reason': 'insufficient_cash'})
    broker_service.app.dependency_overrides[broker_service.owner] = lambda: None
    try:
        with TestClient(broker_service.app, base_url='http://localhost') as client:
            prefix = '/execution/api/review'
            body = order('1').model_dump(mode='json')
            headers = {'Origin': 'http://localhost:3000', 'X-PaperTrade-Action': 'review-only'}
            assert client.post(prefix + '/draft', json=body).status_code == 403
            response = client.post(prefix + '/draft', json=body, headers=headers)
            assert response.status_code == 200
            draft = response.json()['draft']
            receipt = {key: draft[key] for key in ('intent_id', 'digest')}
            response = client.post(prefix + '/record', json=receipt, headers=headers)
            assert response.json()['state'] == 'reviewed_not_authorized'
            assert response.json()['dispatched'] is False
            assert client.post(prefix + '/record', json={**receipt, 'digest': '0' * 64},
                               headers=headers).status_code == 409
    finally:
        broker_service.app.dependency_overrides.pop(broker_service.owner, None)
