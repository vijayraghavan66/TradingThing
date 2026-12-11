import json
import sqlite3
import time

import pytest

from app.api import mission_control as mc


@pytest.mark.parametrize("kind", ["swing", "books", "protection"])
def test_unmarked_equity_stays_unknown(kind):
    book = dict(equity=None, cash=800_000_000, realized=0, fees=100,
                positions=2, fills=2, closes=0)
    if kind == "swing":
        data = {"books": {"strategy": book}}
    elif kind == "books":
        data = {"books": [{**book, "model": "model", "initial_capital": 1_000_000_000,
                           "positions": [{}, {}]}]}
    else:
        data = {"books": {"strategy": {"start": 1000, "cash": 800}},
                "results": {"strategy": {"equity": None}}}
    row, = mc.book_rows(kind, data, 1e6, "USD", "test", False)
    assert row["equity"] is None
    assert row["return_net"] is None
    if kind != "protection":
        assert row["cash"] == 800
        assert row["positions"] == 2


def test_book_counts_include_all_model_versions():
    data = {"books": [dict(model="model", equity=1000, cash=1000, initial_capital=1000,
                           realized=0, fees=0, positions=[], pending={"side": "buy"})],
            "versions": [dict(model="model", entries=8, exits=8),
                         dict(model="model", entries=1, exits=1)]}
    row, = mc.book_rows("books", data, 1, "USD", "test", False)
    assert (row["fills"], row["closes"], row["pending"]) == (18, 9, 1)


def test_original_benchmark_recorded_exits(tmp_path, monkeypatch):
    with sqlite3.connect(tmp_path / "paper_trading.db") as db:
        db.executescript("""
            create table portfolios(id,initial_capital,current_capital,cash_balance,unrealized_pnl,
                realized_pnl,total_entry_costs,total_exit_costs);
            insert into portfolios values(1,100000,100295.45,10000,295.45,0,10,5);
            create table trades(portfolio_id,side);
            insert into trades values(1,'BUY'),(1,'BUY'),(1,'BUY'),(1,'BUY'),(1,'BUY'),(1,'BUY'),(1,'SELL');
            create table positions(portfolio_id,quantity);
            create table portfolio_valuations(observed_at,equity,cash,realized,unrealized,initial,market,portfolio_id,bucket);
        """)
    monkeypatch.setattr(mc, "BACKEND", tmp_path)
    book = mc.operational_benchmark()
    assert (book["fills"], book["closes"]) == (7, 1)


@pytest.mark.parametrize("state,expected", [("complete", 0), ("window_closed", 0),
                                           ("active", 1), ("exit_pending", 1)])
def test_swing_schedule_history_is_not_a_pending_order(tmp_path, state, expected):
    path = tmp_path / "status.json"
    path.write_text(json.dumps(dict(at=time.time(), next_pending=[["2026-12-11", 1796960700]],
        books={"strategy": dict(equity=1000, cash=1000, realized=0, fees=0, positions=0,
                                fills=0, closes=0, plan={"state": state})})))
    worker = mc.classify("test", "test", path, "swing", 1, "USD", True, {"test": 1}, time.time())
    assert worker["pending_orders"] == expected


@pytest.mark.parametrize("bad_data", [
    [],
    {"books": {"strategy": {"cash": 100}}},
    {"events": [{"at": "invalid", "action": "BUY"}]},
    {"metrics": ["invalid"]},
    {"metrics": {"loop": {"p50": float("nan")}}},
    {"books": {"strategy": {"equity": float("nan")}}},
])
async def test_bad_worker_does_not_break_dashboard(client, monkeypatch, tmp_path, bad_data):
    good = tmp_path / "good.json"
    bad = tmp_path / "bad.json"
    good.write_text(json.dumps({"at": time.time(), "fresh_quotes": 3}))
    bad.write_text(json.dumps(bad_data))
    monkeypatch.setattr(mc, "WORKERS", [
        ("bad", "bad", bad, "swing", 1e6, "USD", True),
        ("good", "good", good, "shadow", None, None, False),
    ])
    monkeypatch.setattr(mc, "extra_registry", lambda: [])
    monkeypatch.setattr(mc, "LEDGERS", [])
    monkeypatch.setattr(mc, "operational_benchmark", lambda: dict(name="benchmark", fills=7, closes=1, return_net=0.01))
    monkeypatch.setattr(mc, "launchd_pids", lambda: {"bad": 1, "good": 1})
    monkeypatch.setattr(mc, "next_swing_evaluations", lambda now: {})
    monkeypatch.setattr(mc, "swing_comparisons", lambda now: [])
    monkeypatch.setattr(mc, "operational_crypto", lambda: dict(name="crypto", positions=0, fills=0, equity=1000))
    response = await client.get("/api/system/mission-control")
    assert response.status_code == 200
    data = response.json()
    assert data["counts"]["unhealthy"] == 1
    assert data["counts"]["healthy"] == 1
    assert data["counts"]["completed_trades"] == 1
    assert data["counts"]["profitable_portfolios"] == 1
    assert "invalid telemetry" in data["workers"][0]["errors"][0]
    assert data["workers"][1]["fresh_quotes"] == 3


async def test_locked_ledger_and_missing_benchmark_are_visible(client, monkeypatch, tmp_path):
    path = tmp_path / "locked.sqlite3"
    with sqlite3.connect(path) as cx:
        cx.execute("create table portfolios(name,market,capital,cash,fees,realized)")
    monkeypatch.setattr(mc, "WORKERS", [])
    monkeypatch.setattr(mc, "extra_registry", lambda: [])
    monkeypatch.setattr(mc, "LEDGERS", [("locked", path, "legacy", "backend")])
    monkeypatch.setattr(mc, "operational_benchmark", lambda: {"name": "benchmark", "error": "missing"})
    monkeypatch.setattr(mc, "launchd_pids", lambda: {})
    monkeypatch.setattr(mc, "next_swing_evaluations", lambda now: {})
    monkeypatch.setattr(mc, "swing_comparisons", lambda now: [])
    monkeypatch.setattr(mc, "operational_crypto", lambda: dict(name="crypto", positions=0, fills=0, equity=1000))
    with sqlite3.connect(path) as writer:
        writer.execute("begin exclusive")
        response = await client.get("/api/system/mission-control")
    assert response.status_code == 200
    data = response.json()
    assert data["counts"]["worker_errors"] == 2
    assert any("database is locked" in err for err in data["ledger_errors"])
    assert "Benchmark: missing" in data["ledger_errors"]


def comparison_ledger(tmp_path):
    home = tmp_path / "swing"
    home.mkdir()
    path = home / "swing.sqlite3"
    with sqlite3.connect(path) as db:
        db.executescript("""
            create table config(market,started);
            create table checkpoints(at,book,equity);
            create table cash(book,balance);
            create table fills(book,side,fee,pnl,at);
            create table position(book,symbol);
            create table plans(book,due,target);
            insert into config values('nse',1796880000);
            insert into cash values('strategy',90000000000),('passive',50000000000);
            insert into position values('strategy','A.NS'),('passive','B.NS');
            insert into plans values('passive',1,'["B.NS","C.NS"]'),('strategy',1,'["A.NS"]');
            insert into fills values('strategy','BUY',1000000,null,1796960700),
                ('passive','BUY',2000000,null,1796960700);
        """)
    return path


def test_swing_comparison_matches_only_observed_minutes_and_keeps_realized_distinct(tmp_path, monkeypatch):
    path = comparison_ledger(tmp_path)
    at = 1796983140
    with sqlite3.connect(path) as db:
        db.executemany("insert into checkpoints values(?,?,?)",
                       [(0,"strategy",100_000_000_000), (0,"passive",100_000_000_000),
                        (at-60,"strategy",101_000_000_000), (at-60,"passive",99_000_000_000),
                        (at,"strategy",101_500_000_000), (at+60,"passive",102_000_000_000)])
    monkeypatch.setattr(mc, "SUPPORT", tmp_path)
    monkeypatch.setattr(mc, "SWING_HOMES", {"test": ("swing","nse",20)})
    before = path.read_bytes()
    item, = mc.swing_comparisons(at+1000)
    assert path.read_bytes() == before
    assert item["latest"]["at"] == at-60  # No nearest-neighbour or forward-filled matching.
    assert item["matched_minutes"] == 1  # Initialization cash before the first plan is not a forward session.
    assert item["latest"]["excess_return"] == pytest.approx(.02)
    assert item["books"]["strategy"]["realized"] == 0
    assert item["books"]["strategy"]["unrealized_liquidation_pnl"] == 1000
    assert item["passive_coverage"]["unfilled_symbols"] == ["C.NS"]
    assert item["passive_coverage"]["cash"] == 50000
    assert item["valuation_kind"] == "historical_net_liquidation_estimate"
    assert len(item["history"]) == 1


def test_swing_comparison_does_not_mix_post_mark_trades_into_unrealized_pnl(tmp_path, monkeypatch):
    path = comparison_ledger(tmp_path)
    with sqlite3.connect(path) as db:
        db.executemany("insert into checkpoints values(?,?,?)",
                       [(1796983140,"strategy",101_000_000_000), (1796983140,"passive",99_000_000_000)])
        db.execute("insert into fills values('strategy','SELL',1000000,200000000,1796983150)")
    monkeypatch.setattr(mc, "SUPPORT", tmp_path)
    monkeypatch.setattr(mc, "SWING_HOMES", {"test": ("swing","nse",20), "bad": ("absent","nse",20)})
    good, bad = mc.swing_comparisons(1796984000)
    assert good["books"]["strategy"]["realized"] == 200
    assert good["books"]["strategy"]["unrealized_liquidation_pnl"] is None
    assert good["latest"]["strategy_nlv"] == 101000
    assert "error" in bad and "error" not in good


def test_operational_crypto_legacy_counter_is_not_fabricated_fill_history(tmp_path, monkeypatch):
    with sqlite3.connect(tmp_path / "paper_trading.db") as db:
        db.executescript("""
            create table crypto_portfolios(id,initial_capital,cash_balance,realized_pnl,total_entry_costs,total_exit_costs,total_trades);
            create table crypto_positions(portfolio_id,quantity);
            create table crypto_fills(portfolio_id,side);
            insert into crypto_portfolios values(1,1000,975.15,-24.85,9.47,9.43,41);
        """)
    monkeypatch.setattr(mc, "BACKEND", tmp_path)
    book = mc.operational_crypto()
    assert book["equity"] == 975.15 and book["realized"] == -24.85
    assert book["fees"] == pytest.approx(18.9)
    assert book["fills"] == book["closes"] == 0 and book["legacy_trade_count"] == 41
    with sqlite3.connect(tmp_path / "paper_trading.db") as db:
        db.execute("insert into crypto_positions values(1,1)")
    assert mc.operational_crypto()["equity"] is None
