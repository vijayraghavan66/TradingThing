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
    monkeypatch.setattr(mc, "operational_benchmark", lambda: {"name": "benchmark"})
    monkeypatch.setattr(mc, "launchd_pids", lambda: {"bad": 1, "good": 1})
    monkeypatch.setattr(mc, "next_swing_evaluations", lambda now: {})
    response = await client.get("/api/system/mission-control")
    assert response.status_code == 200
    data = response.json()
    assert data["counts"]["unhealthy"] == 1
    assert data["counts"]["healthy"] == 1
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
    with sqlite3.connect(path) as writer:
        writer.execute("begin exclusive")
        response = await client.get("/api/system/mission-control")
    assert response.status_code == 200
    data = response.json()
    assert data["counts"]["worker_errors"] == 2
    assert any("database is locked" in err for err in data["ledger_errors"])
    assert "Benchmark: missing" in data["ledger_errors"]
