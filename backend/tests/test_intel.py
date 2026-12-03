import threading, time, random
from decimal import Decimal as D
import pytest
from app.intel.signal import evaluate, round_trip_cost
from app.intel.shadow import ShadowBook

def book(tmp_path, m="crypto", cap="1000"):
    b = ShadowBook(str(tmp_path / "s.db")); b.create("x", m, cap); return b

def trend(n=60, step=0.01): return [100 * (1 + step) ** i for i in range(n)]

def test_hold_on_insufficient_data():
    s = evaluate("momentum", [1, 2, 3], "BTC/USD", "crypto"); assert s.action == "HOLD" and s.rejection == "insufficient_data"

def test_edge_below_cost_rejected():
    s = evaluate("momentum", trend(60, 0.0001), "BTC/USD", "crypto"); assert s.action == "HOLD" and "cost" in s.rejection

def test_strong_trend_buys_and_expires():
    s = evaluate("momentum", trend(60, 0.01), "BTC/USD", "crypto", now=1000.0)
    assert s.action == "BUY" and s.probability is None and s.experimental
    assert s.expired(1000 + 10**6) and not s.expired(1000.0)

def test_buy_sell_accounting_exact(tmp_path):
    b = book(tmp_path); sig = evaluate("momentum", trend(), "BTC/USD", "crypto")
    assert b.buy("x", sig, 100, "k1") == "filled"
    s = b.summary("x", {"BTC/USD": 100})
    assert D(s["equity"]) == D(s["cash"]) + D(s["market_value"])
    assert D(s["net_pnl"]) < 0  # fees+slippage must show as a loss at flat price
    assert b.sell("x", "BTC/USD", 100, "k2", "manual") == "filled"
    s = b.summary("x", {})
    assert s["open_positions"] == 0 and D(s["equity"]) == D(s["cash"])
    assert D(s["net_pnl"]) == D(s["realized"])  # no open pos: net == realized
    assert D(s["realized"]) < 0

def test_idempotent_and_duplicate(tmp_path):
    b = book(tmp_path); sig = evaluate("momentum", trend(), "BTC/USD", "crypto")
    assert b.buy("x", sig, 100, "k") == "filled"
    assert b.buy("x", sig, 100, "k") == "duplicate"
    assert b.buy("x", sig, 100, "k2") == "rejected:already_held"

def test_no_overspend_and_max_positions(tmp_path):
    b = book(tmp_path, "crypto", "100")
    for i in range(6):
        sig = evaluate("momentum", trend(), f"C{i}/USD", "crypto"); r = b.buy("x", sig, 10, f"k{i}", max_pos=3)
        if i >= 3: assert r == "rejected:max_positions"
    s = b.summary("x", {}); assert D(s["cash"]) >= 0

def test_expired_signal_rejected(tmp_path):
    b = book(tmp_path); sig = evaluate("momentum", trend(), "BTC/USD", "crypto", now=1.0)
    assert b.buy("x", sig, 100, "k", now=10**9) == "rejected:not_actionable"

def test_concurrent_same_symbol_single_fill(tmp_path):
    b = book(tmp_path); sig = evaluate("momentum", trend(), "BTC/USD", "crypto"); res = []
    ts = [threading.Thread(target=lambda i=i: res.append(b.buy("x", sig, 100, f"c{i}"))) for i in range(8)]
    [t.start() for t in ts]; [t.join() for t in ts]
    assert res.count("filled") == 1 and len(b.open_positions("x")) == 1

def test_stop_loss_and_stale_skip(tmp_path):
    b = book(tmp_path); sig = evaluate("momentum", trend(), "BTC/USD", "crypto"); b.buy("x", sig, 100, "k", profile="intraday")
    now = time.time()
    assert b.check_exits("x", {"BTC/USD": 50}, now=now, price_ts={"BTC/USD": now - 999})[0][1] == "stale_price_skipped"
    out = b.check_exits("x", {"BTC/USD": 50}, now=now, price_ts={"BTC/USD": now})
    assert out[0][1] == "filled" and not b.open_positions("x")

def test_nse_whole_shares(tmp_path):
    b = book(tmp_path, "nse", "100000"); sig = evaluate("momentum", trend(), "RELIANCE.NS", "nse"); b.buy("x", sig, 1339.7, "k")
    q = b.open_positions("x")["RELIANCE.NS"]["qty"]; assert q == q.to_integral_value()

def test_promotion_requires_evidence_and_confirm(tmp_path):
    b = book(tmp_path)
    assert b.request_promotion("x", {"trades": 3, "profit_factor": 3, "net_pnl": "50"})["status"] == "experimental"
    assert b.promote("x", True)["promoted"] is False
    assert b.request_promotion("x", {"trades": 40, "profit_factor": 1.5, "net_pnl": "50"})["status"] == "candidate"
    assert b.promote("x", False)["promoted"] is False
    assert b.promote("x", True)["promoted"] is True


def test_shadow_runner_submitted_quotes_drive_only_shadow_book(tmp_path):
    from app.intel.runner import ShadowRunner
    from app.intel.shadow import ShadowBook
    from app.data.market_stream import MarketStream
    p = str(tmp_path / 'shadow.db')
    b = ShadowBook(p)
    b.create('test', 'crypto', '1000')
    b.configure('test', 'scalping', 'momentum', True)
    runner = ShadowRunner(b, 'crypto', MarketStream('crypto'), ['BTC/USD'])
    start = 1800000000
    def quote(t, price, now=None):
        runner.step(dict(symbol='BTC/USD', last_price=price, bid=price - .01, ask=price + .01,
                         timestamp=t, ingest_wall_ms=t * 1000), now=t if now is None else now)
    for i in range(32):
        quote(start + i * 10, 100 + i)
    assert runner.events == 32
    assert b.fills('test')[0]['side'] == 'BUY'
    quote(start + 320, 30, now=start + 1000)
    assert len(b.fills('test')) == 1
    b.configure('test', 'scalping', 'momentum', False)
    quote(start + 330, 30)
    assert b.fills('test')[0]['side'] == 'SELL'
    assert b.fills('test')[0]['reason'] == 'stop_loss'
    assert ShadowBook(p).configurations('crypto') == [('test', 'scalping', 'momentum', 0)]
