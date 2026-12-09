from concurrent.futures import ThreadPoolExecutor
from threading import Event

import httpx
import pytest
from fastapi.testclient import TestClient

from app import broker_service
from app.broker import BrokerError, Mode, Upstox
from app.broker_gateway import Change, Gateway, Modify, Order
from app.broker_oauth import callback_code

KEYS = [str(i) * 32 for i in range(1, 9)]
OWNER = ('owner', 'fixture-password-only')
PAYLOAD = dict(instrument_token='NSE_EQ|INE002A01018', transaction_type='BUY',
               product='D', quantity=1, order_type='LIMIT', price='100')


class Secrets:
    def get(self, name):
        return {'owner-password': OWNER[1], 'sandbox-token': 'sandbox-fixture',
                'account-token': 'read-fixture'}.get(name)


def build(tmp_path, handler):
    return Gateway(tmp_path / 'sandbox.sqlite3', Upstox(Secrets(), transport=httpx.MockTransport(handler)))


def ack(req):
    return httpx.Response(200, json={'status': 'success', 'data': {'order_ids': ['ABC01']}})


def test_route_isolation_and_sandbox_actions(tmp_path):
    calls = []
    gw = build(tmp_path, lambda req: (calls.append(req), ack(req))[1])
    order = Order(**PAYLOAD)
    for mode in (Mode.LIVE, Mode.PAPER, 'sandbox'):
        with pytest.raises(BrokerError):
            gw.execute(mode, 'place', KEYS[0], order)
    assert calls == []
    result = gw.execute(Mode.SANDBOX, 'place', KEYS[0], order)
    assert result['state'] == 'acknowledged' and 'filled_quantity' not in result['result']
    assert gw.execute(Mode.SANDBOX, 'place', KEYS[0], order) == result
    with pytest.raises(BrokerError, match='idempotency_conflict'):
        gw.execute(Mode.SANDBOX, 'place', KEYS[0], order.model_copy(update={'quantity': 2}))
    gw.execute(Mode.SANDBOX, 'modify', KEYS[1], Modify(order_id='ABC01', order=order))
    gw.execute(Mode.SANDBOX, 'cancel', KEYS[2], Change(order_id='ABC01'))
    assert [(r.method, r.url.path) for r in calls] == [
        ('POST', '/v3/order/place'), ('PUT', '/v3/order/modify'), ('DELETE', '/v3/order/cancel')]
    for req in calls:
        assert req.url.host == 'api-sandbox.upstox.com'
        assert req.headers['Authorization'] == 'Bearer sandbox-fixture'
    assert calls[-1].url.params['order_id'] == 'ABC01'
    assert order.instrument_token not in calls[1].content.decode()


@pytest.mark.parametrize('response,expected', [
    (httpx.Response(401), 'rejected'),
    (httpx.Response(422, json={'status': 'error'}), 'rejected'),
    (httpx.Response(302, headers={'Location': 'https://api-hft.upstox.com/v3/order/place'}), 'unknown'),
    (httpx.Response(200, json={'status': 'success', 'data': {}}), 'unknown'),
])
def test_broker_failure_not_a_fill(tmp_path, response, expected):
    calls = []
    gw = build(tmp_path, lambda r: (calls.append(r), response)[1])
    assert gw.execute(Mode.SANDBOX, 'place', KEYS[0], Order(**PAYLOAD))['state'] == expected
    assert len(calls) == 1


def test_timeout_atomic_restart_and_append_only(tmp_path):
    def timeout(req):
        raise httpx.ReadTimeout('fixture timed out')
    order = Order(**PAYLOAD)
    gw = build(tmp_path, timeout)
    recorded = gw.execute(Mode.SANDBOX, 'place', KEYS[0], order)
    assert recorded['state'] == 'unknown'
    calls = []
    restarted = build(tmp_path, lambda r: (calls.append(r), ack(r))[1])
    assert restarted.execute(Mode.SANDBOX, 'place', KEYS[0], order) == recorded
    with pytest.raises(BrokerError, match='sandbox_order_unresolved'):
        restarted.execute(Mode.SANDBOX, 'place', KEYS[1], order)
    assert not calls
    with restarted.connection() as cx:
        with pytest.raises(Exception, match='append only'):
            cx.execute('DELETE FROM sandbox_events')


def test_concurrent_duplicate_only_dispatches_once(tmp_path):
    entered, release = Event(), Event()

    def wait(req):
        entered.set()
        assert release.wait(5)
        return ack(req)

    gw = build(tmp_path, wait)
    args = (Mode.SANDBOX, 'place', KEYS[0], Order(**PAYLOAD))
    with ThreadPoolExecutor() as executor:
        future = executor.submit(gw.execute, *args)
        try:
            assert entered.wait(5)
            assert gw.execute(*args)['state'] == 'dispatching'
        finally:
            release.set()
        assert future.result(timeout=5)['state'] == 'acknowledged'


def test_owner_origin_and_zero_funds_fixture(tmp_path, monkeypatch):
    calls = []

    def handler(req):
        calls.append(req)
        assert req.method == 'GET' and req.url.host == 'api.upstox.com'
        assert req.headers['Authorization'] == 'Bearer read-fixture'
        return httpx.Response(200, json={'status': 'success', 'data': {'equity': {'available_margin': 0}}})

    monkeypatch.setattr(broker_service, 'gateway', lambda gw=build(tmp_path, handler): gw)
    headers = {'X-PaperTrade-Action': 'sandbox', 'Idempotency-Key': KEYS[0]}
    with TestClient(broker_service.app, base_url='http://127.0.0.1', client=('127.0.0.1', 5000)) as client:
        assert client.get('/').status_code == 401
        assert client.get('/', auth=OWNER).headers['cache-control'] == 'no-store'
        assert client.get('/api/account/funds').status_code == 401
        assert client.get('/api/account/funds', auth=OWNER).json()['data']['equity']['available_margin'] == 0
        assert client.post('/api/sandbox/place', auth=OWNER, json=PAYLOAD, headers={**headers, 'Origin': 'https://example.org'}).status_code == 403
        assert client.post('/api/live/place', auth=OWNER, json=PAYLOAD, headers=headers).json()['detail'] == 'live_mutations_disabled'
        assert client.post('/api/paper/place', auth=OWNER, json=PAYLOAD, headers=headers).status_code == 409
        assert client.get('/health', headers={'Host': 'example.org'}).status_code == 400
    assert len(calls) == 1


def test_pause_survives_restart_and_allows_cancel(tmp_path):
    calls = []
    handler = lambda req: (calls.append(req), ack(req))[1]
    gw = build(tmp_path, handler)
    order = Order(**PAYLOAD)
    gw.execute(Mode.SANDBOX, 'place', KEYS[0], order)
    gw.pause_file.touch()
    restarted = build(tmp_path, handler)
    with pytest.raises(BrokerError, match='sandbox_entries_paused'):
        restarted.execute(Mode.SANDBOX, 'place', KEYS[1], order)
    with pytest.raises(BrokerError, match='sandbox_entries_paused'):
        restarted.execute(Mode.SANDBOX, 'modify', KEYS[2], Modify(order_id='ABC01', order=order))
    assert restarted.execute(Mode.SANDBOX, 'cancel', KEYS[3], Change(order_id='ABC01'))['state'] == 'acknowledged'
    assert len(calls) == 2


def test_oauth_state_and_exact_redirect():
    uri = 'http://127.0.0.1:8000/callback'
    assert callback_code(uri, uri + '?code=fake&state=nonce', 'nonce') == 'fake'
    for suffix in ('?code=fake&state=other', '?code=fake&state=nonce&state=nonce', '/wrong?code=fake&state=nonce'):
        with pytest.raises(ValueError):
            callback_code(uri, uri + suffix, 'nonce')
