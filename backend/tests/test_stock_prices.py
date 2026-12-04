"""Global stock price finder: normalisation, batching, honest statuses."""
from __future__ import annotations

import time

import pytest
from fastapi.testclient import TestClient

from app.services import stock_prices
from app.services.stock_prices import (
    NOT_FOUND,
    OK,
    RATE_LIMITED,
    lookup_many,
    norm_symbol,
)


@pytest.fixture(autouse=True)
def _clean_state():
    stock_prices._cache.clear()
    stock_prices._crumb_state = None
    stock_prices._cooldown_until = 0.0
    yield
    stock_prices._cache.clear()
    stock_prices._cooldown_until = 0.0


def test_norm_symbol_handles_prefixes_suffixes_and_class_shares():
    assert norm_symbol("aapl") == "AAPL"
    assert norm_symbol("NSE:reliance") == "RELIANCE.NS"
    assert norm_symbol("nasdaq:msft") == "MSFT"
    assert norm_symbol("AAPL.US") == "AAPL"
    assert norm_symbol("brk.b") == "BRK-B"
    assert norm_symbol("SAP.DE") == "SAP.DE"
    assert norm_symbol("BTC-USD") == "BTC-USD"
    assert norm_symbol("^NSEI") == "^NSEI"
    assert norm_symbol("Reliance Industries") == "Reliance Industries"
    assert norm_symbol("  ") is None
    assert norm_symbol("null") is None


def test_lookup_many_batches_and_marks_missing(monkeypatch):
    calls: list[list[str]] = []

    def fake_batch(symbols):
        calls.append(list(symbols))
        return {
            "AAPL": {"symbol": "AAPL", "regularMarketPrice": 200.0,
                     "longName": "Apple Inc.", "currency": "USD",
                     "fullExchangeName": "NasdaqGS"},
            "MSFT": {"symbol": "MSFT", "regularMarketPrice": 400.0,
                     "longName": "Microsoft Corporation", "currency": "USD",
                     "fullExchangeName": "NasdaqGS"},
        }

    monkeypatch.setattr(stock_prices, "_quote_batch", fake_batch)
    monkeypatch.setattr(stock_prices, "_chart_quote", lambda s: None)
    monkeypatch.setattr(stock_prices, "_search_symbol", lambda q, **k: None)

    out = lookup_many(["AAPL", "MSFT", "NOPE123"])
    assert [r["status"] for r in out] == [OK, OK, NOT_FOUND]
    assert out[0]["price"] == 200.0
    assert out[0]["company_name"] == "Apple Inc."
    assert out[2]["price"] == ""
    assert calls == [["AAPL", "MSFT", "NOPE123"]]


def test_chart_fallback_fills_missing_symbol(monkeypatch):
    monkeypatch.setattr(stock_prices, "_quote_batch", lambda symbols: {})
    monkeypatch.setattr(
        stock_prices,
        "_chart_quote",
        lambda symbol: {
            "symbol": symbol,
            "regularMarketPrice": 3474.0,
            "chartPreviousClose": 3447.0,
            "longName": "Toyota Motor Corporation",
            "currency": "JPY",
            "fullExchangeName": "Tokyo",
        },
    )
    monkeypatch.setattr(stock_prices, "_search_symbol", lambda q, **k: None)

    out = lookup_many(["7203.T"])
    assert out[0]["status"] == OK
    assert out[0]["source"] == "Yahoo Finance (chart)"
    assert out[0]["price"] == 3474.0
    assert out[0]["previous_close"] == 3447.0
    assert out[0]["change"] == 27.0
    assert out[0]["company_name"] == "Toyota Motor Corporation"


def test_company_name_resolves_through_search(monkeypatch):
    monkeypatch.setattr(stock_prices, "_quote_batch", lambda symbols: {})
    monkeypatch.setattr(
        stock_prices,
        "_search_symbol",
        lambda q, **k: {
            "symbol": "RELIANCE.NS",
            "name": "Reliance Industries Limited",
            "exchange": "NSE",
            "score": 22076.0,
        } if "Reliance" in q else None,
    )
    monkeypatch.setattr(
        stock_prices,
        "_chart_quote",
        lambda symbol: {
            "symbol": symbol,
            "regularMarketPrice": 1335.3,
            "chartPreviousClose": 1335.7,
            "longName": "Reliance Industries Limited",
            "currency": "INR",
            "fullExchangeName": "NSE",
        },
    )

    out = lookup_many(["Reliance Industries"])
    assert out[0]["status"] == OK
    assert out[0]["resolved_symbol"] == "RELIANCE.NS"
    assert out[0]["match_type"] == "search"
    assert out[0]["currency"] == "INR"


def test_rate_limit_is_reported_not_raised(monkeypatch):
    def boom(symbols):
        raise stock_prices.RateLimited

    monkeypatch.setattr(stock_prices, "_quote_batch", boom)
    monkeypatch.setattr(stock_prices, "_chart_quote", lambda s: None)
    monkeypatch.setattr(stock_prices, "_search_symbol", lambda q, **k: None)

    out = lookup_many(["AAPL", "MSFT"])
    assert [r["status"] for r in out] == [RATE_LIMITED, RATE_LIMITED]


def test_processor_keeps_input_column_and_adds_quote_columns(monkeypatch):
    from app.engine.processors.stock_prices import process_stock_price

    monkeypatch.setattr(
        stock_prices,
        "lookup_one",
        lambda raw, resolve_names=True: {
            "status": OK,
            "resolved_symbol": "AAPL",
            "match_type": "exact",
            "match_score": "",
            "company_name": "Apple Inc.",
            "price": 200.0,
            "currency": "USD",
            "source": "Yahoo Finance",
        },
    )
    row = process_stock_price({"symbol": "AAPL", "note": "keep me"}, {})
    assert row["symbol"] == "AAPL"          # input column preserved
    assert row["note"] == "keep me"         # other columns preserved
    assert row["price"] == 200.0
    assert row["status"] == OK


def test_stock_tool_api_end_to_end(auth_client: TestClient, monkeypatch):
    def fake_many(queries, resolve_names=True):
        rows = []
        for q in queries:
            rows.append({
                "status": OK,
                "resolved_symbol": "AAPL",
                "match_type": "exact",
                "match_score": "",
                "company_name": "Apple Inc.",
                "exchange": "NasdaqGS",
                "currency": "USD",
                "price": 200.0,
                "change": 1.5,
                "change_percent": 0.75,
                "market_cap": 3_000_000_000_000,
                "pe_ratio": 30.0,
                "quote_time": "2026-12-04T20:00:00Z",
                "source": "Yahoo Finance",
            })
        return rows

    monkeypatch.setattr(stock_prices, "lookup_many", fake_many)

    res = auth_client.post(
        "/api/v1/tools/stock-price-finder/run",
        data={
            "input_text": "AAPL\nMSFT",
            "config": '{"input_column": "value", "batch_size": 50}',
        },
    )
    assert res.status_code == 202, res.text
    job = res.json()["job"]
    assert job["total_records"] == 2

    detail = job
    for _ in range(60):
        detail = auth_client.get(f"/api/v1/jobs/{job['id']}").json()
        if detail["status"] in ("completed", "failed", "canceled"):
            break
        time.sleep(0.1)
    assert detail["status"] == "completed", detail.get("error")

    results = auth_client.get(f"/api/v1/jobs/{job['id']}/results").json()
    assert results["total"] == 2
    for col in ("company_name", "price", "currency", "market_cap", "status"):
        assert col in results["columns"]
    assert results["items"][0]["value"] == "AAPL"
    assert results["items"][0]["company_name"] == "Apple Inc."
    assert results["items"][0]["price"] == "200.0" or results["items"][0]["price"] == 200.0
