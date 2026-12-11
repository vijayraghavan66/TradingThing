import asyncio
import threading
import time
from types import SimpleNamespace

import pytest

from app.data import market_stream
from app.data.upstox_provider import NSE_SYMBOL_MAP, UpstoxClient


@pytest.mark.asyncio
async def test_broad_quote_batch_does_not_refresh_operational_feed(monkeypatch):
    import upstox_client

    key = 'NSE_EQ|INE123'
    client = UpstoxClient()
    client._api_client = object()
    client.auth_valid = True

    class Quotes:
        def __init__(self, _):
            pass

        def get_full_market_quote_v3(self, **kwargs):
            assert kwargs['instrument_key'] == key
            return {'status': 'success', 'data': {'NSE_EQ:TEST': {
                'instrument_token': key, 'last_price': 100,
                'depth': {'buy': [{'price': 99, 'quantity': 25}],
                          'sell': [{'price': 101, 'quantity': 30}]}}}}

    monkeypatch.setattr(upstox_client, 'MarketQuoteV3Api', Quotes)
    quote = (await client.get_quotes_by_key({'TEST.NS': key}))['TEST.NS']
    assert (quote['bid'], quote['ask'], quote['bid_qty']) == (99, 101, 25)
    assert client._last_data_update is None
    assert await client.get_quotes_by_key({'TEST.NS': key}, operational=True)
    assert client._last_data_update is not None


@pytest.mark.asyncio
async def test_bulk_research_quotes_keep_operational_limit(monkeypatch):
    import upstox_client

    client = UpstoxClient()
    client._api_client = object()
    calls = []

    class Quotes:
        def __init__(self, _):
            pass

        def get_full_market_quote_v3(self, **kwargs):
            keys = kwargs['instrument_key'].split(',')
            calls.append(len(keys))
            return {'status': 'success', 'data': {key: {'last_price': 100} for key in keys}}

    monkeypatch.setattr(upstox_client, 'MarketQuoteV3Api', Quotes)
    instruments = {f'SYM{i}.NS': f'NSE_EQ|ISIN{i}' for i in range(250)}
    assert not await client.get_quotes_by_key(instruments, operational=True)
    assert len(await client.get_quotes_by_key(instruments)) == 250
    assert not await client.get_quotes_by_key(dict(instruments, extra='NSE_EQ|EXTRA'))
    assert calls == [250]
    assert client._last_data_update is None


@pytest.fixture
def fake_feed(monkeypatch):
    import upstox_client.feeder

    class Streamer:
        instances = []
        def __init__(self, _client, keys, mode):
            self.keys, self.mode = keys, mode
            self.events, self.extra = {}, []
            self.feeder = object()
            self.closed = False
            self.instances.append(self)

        def on(self, event, callback):
            self.events[event] = callback

        def auto_reconnect(self, enabled):
            assert enabled is False

        def connect(self):
            assert threading.current_thread() is not threading.main_thread()

        def disconnect(self):
            self.closed = True
            self.events['close'](1000, None)

        def subscribe(self, keys, mode):
            self.extra.append((keys, mode))

    monkeypatch.setattr(upstox_client.feeder, 'MarketDataStreamerV3', Streamer)
    monkeypatch.setattr(market_stream, 'nse_stream', market_stream.MarketStream('nse'))
    client = UpstoxClient()
    client._api_client = object()
    return client, Streamer.instances


@pytest.mark.asyncio
async def test_sdk_callbacks_fan_out_all_symbols_and_keep_exchange_timestamp(fake_feed):
    client, instances = fake_feed
    symbols = ['RELIANCE.NS', 'TCS.NS', 'ICICIBANK.NS']
    assert NSE_SYMBOL_MAP['ICICIBANK.NS'] == 'NSE_EQ|INE090A01021'
    try:
        await asyncio.gather(*(client.ensure_websocket(symbols) for _ in range(8)))
        assert len(instances) == 1
        streamer = instances[0]
        assert streamer.keys == sorted(NSE_SYMBOL_MAP[s] for s in symbols)
        await asyncio.to_thread(streamer.events['open'])
        assert await client.ensure_websocket(symbols)
        assert not streamer.extra
        assert await client.ensure_websocket(['INFY.NS'])
        assert streamer.extra == [([NSE_SYMBOL_MAP['INFY.NS']], 'ltpc')]
        q = asyncio.Queue()
        market_stream.nse_stream.attach(q, symbols)
        stamp = int(time.time() * 1000) - 200
        feed = {'feeds': {NSE_SYMBOL_MAP[s]: {'ltpc': {'ltp': 100, 'ltt': str(stamp)}} for s in symbols}}
        await asyncio.to_thread(streamer.events['message'], {'type': 'market_info'})
        await asyncio.to_thread(streamer.events['message'], feed)
        await asyncio.to_thread(streamer.events['message'], feed)
        ticks = [await asyncio.wait_for(q.get(), 1) for _ in symbols]
        assert {tick['symbol'] for tick in ticks} == set(symbols)
        assert all(tick['exchange_timestamp_provided'] and tick['source'] == 'upstox_ws'
                   and tick['ingest_ts'] >= tick['provider_ts'] for tick in ticks)
        assert all(client.ws_symbol_fresh(s, 10) for s in symbols)
        assert not client.ws_symbol_fresh('INFY.NS', 10)
        assert client.websocket_status()['symbols']['TCS.NS']['count'] == 1
        await asyncio.to_thread(streamer.events['message'], {'feeds': {
            NSE_SYMBOL_MAP['TCS.NS']: {'ltpc': {'ltp': 101, 'ltt': str(stamp - 1)}},
            NSE_SYMBOL_MAP['INFY.NS']: {'ltpc': {'ltp': 101}},
        }})
        await asyncio.sleep(0)
        assert q.empty()
    finally:
        await client.disconnect_websocket()


@pytest.mark.asyncio
async def test_429_cooldown_has_one_owner_and_reconnect_resubscribes(fake_feed):
    client, instances = fake_feed
    try:
        assert not await client.ensure_websocket(['RELIANCE.NS'])
        old = instances[0]
        old.events['error'](SimpleNamespace(status_code=429, resp_headers={'Retry-After': '180'}))
        old.events['close'](None, None)
        await asyncio.sleep(0)
        assert client.websocket_status()['retry_after_s'] >= 179
        assert not await client.ensure_websocket(['TCS.NS'])
        assert old.closed and len(instances) == 1
        client._ws_retry_at = 0
        assert not await client.ensure_websocket()
        new = instances[1]
        old.events['open']()
        await asyncio.sleep(0)
        assert not client.ws_connected
        new.events['open']()
        await asyncio.sleep(0)
        assert client.ws_connected
        assert new.keys == sorted(NSE_SYMBOL_MAP[s] for s in ('RELIANCE.NS', 'TCS.NS'))
        new.events['close'](1006, None)
        await asyncio.sleep(0)
        assert not client.ws_connected
        assert not await client.ensure_websocket()
        assert len(instances) == 2
    finally:
        await client.disconnect_websocket()
