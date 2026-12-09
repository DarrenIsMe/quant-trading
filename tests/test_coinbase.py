import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
import requests

from market_data import coinbase
from market_data.models import parse_utc

# Synthetic payloads exercise the documented Coinbase schema without network access.
START = datetime(2025, 1, 1, tzinfo=UTC)


def trade_row(trade_id, **changes):
    row = {
        "trade_id": trade_id,
        "time": "2025-01-01T08:00:00.012345+08:00",
        "price": "100.10000001",
        "size": "0.01000003",
        "side": "sell",
    }
    row.update(changes)
    return row


def candle_row(open_time):
    return [int(open_time.timestamp()), 99, 104, 101, 103, 0.125]


def mock_pages(monkeypatch, *pages):
    calls = []
    responses = iter(pages)

    def get(url, *, params, timeout):
        calls.append((url, params, timeout))
        status, body, headers = next(responses)
        response = requests.Response()
        response.status_code = status
        response.url = url
        response.headers.update(headers)
        response._content = body if isinstance(body, bytes) else json.dumps(body).encode()
        return response

    monkeypatch.setattr(coinbase.requests, "get", get)
    monkeypatch.setattr(coinbase, "sleep", lambda _: None)
    return calls


@pytest.mark.parametrize("maker,aggressor", [("sell", "buy"), ("buy", "sell")])
def test_normalize_trade_preserves_precision_and_inverts_maker_side(maker, aggressor):
    trade = coinbase.normalize_trade("btc-usd", trade_row(7, side=maker))
    assert trade.trade_id == 7
    assert trade.symbol == "BTC-USD"
    assert trade.timestamp == START.replace(microsecond=12345)
    assert trade.timestamp.tzinfo is UTC
    assert trade.price == Decimal("100.10000001")
    assert trade.quantity == Decimal("0.01000003")
    assert trade.aggressor_side == aggressor


def test_normalize_candle_maps_positional_fields_in_coinbase_order():
    candle = coinbase.normalize_candle(
        "BTC-USD", "1m", candle_row(START), as_of=START + timedelta(seconds=59)
    )
    assert candle.open_time == START
    assert candle.open_time.tzinfo is UTC
    assert (candle.open, candle.high, candle.low, candle.close) == (101, 104, 99, 103)
    assert candle.volume == Decimal("0.125")
    assert not candle.is_closed


def test_parse_utc_requires_an_explicit_offset():
    assert parse_utc("2024-12-31T19:00:00-05:00") == START
    assert parse_utc("2025-01-01T00:00:00Z").tzinfo is UTC
    with pytest.raises(ValueError, match="UTC offset"):
        parse_utc("2025-01-01T00:00:00")


@pytest.mark.parametrize("missing_field", ["price", "trade_id", "time", "side", "size"])
def test_normalize_trade_rejects_missing_required_fields(missing_field):
    row = trade_row(1)
    del row[missing_field]
    with pytest.raises(coinbase.ExchangeError, match=missing_field):
        coinbase.normalize_trade("BTC-USD", row)


def test_fetch_trades_pages_older_records_and_removes_exact_overlap(monkeypatch):
    monkeypatch.setattr(coinbase, "TRADE_PAGE_SIZE", 2)
    calls = mock_pages(
        monkeypatch,
        (200, [trade_row(4), trade_row(3)], {"CB-AFTER": "3"}),
        (200, [trade_row(3), trade_row(2)], {"CB-AFTER": "2"}),
        (200, [trade_row(1)], {"CB-AFTER": "1"}),
    )

    trades = coinbase.fetch_trades("BTC-EUR", limit=4, timeout=2.5)

    assert [trade.trade_id for trade in trades] == [1, 2, 3, 4]
    assert all(trade.symbol == "BTC-EUR" for trade in trades)
    assert [call[1] for call in calls] == [
        {"limit": 2},
        {"limit": 2, "after": "3"},
        {"limit": 1, "after": "2"},
    ]
    assert all(url.endswith("/BTC-EUR/trades") and timeout == 2.5 for url, _, timeout in calls)


def test_fetch_trades_stops_if_cursor_repeats(monkeypatch):
    mock_pages(
        monkeypatch,
        (200, [trade_row(4)], {"CB-AFTER": "same"}),
        (200, [trade_row(3)], {"CB-AFTER": "same"}),
    )
    with pytest.raises(coinbase.ExchangeError, match="made no progress"):
        coinbase.fetch_trades(limit=3)


def test_fetch_candles_filters_page_boundaries_and_sorts(monkeypatch):
    minute = timedelta(minutes=1)
    monkeypatch.setattr(coinbase, "CANDLE_PAGE_WINDOWS", 2)
    calls = mock_pages(
        monkeypatch,
        (200, [candle_row(START + 2 * minute), candle_row(START + minute),
               candle_row(START), candle_row(START - minute)], {}),
        (200, [candle_row(START + 3 * minute), candle_row(START + 2 * minute)], {}),
    )

    candles = coinbase.fetch_candles("BTC-USD", "1m", start=START, end=START + 3 * minute)

    assert [candle.open_time for candle in candles] == [START + i * minute for i in range(3)]
    assert all(candle.is_closed for candle in candles)
    assert len(calls) == 2
    assert calls[0][1] == {
        "start": START.isoformat(),
        "end": (START + 2 * minute).isoformat(),
        "granularity": 60,
    }
    assert calls[1][1]["start"] == (START + 2 * minute).isoformat()


def test_fetch_candles_parses_json_numbers_directly_as_decimal(monkeypatch):
    body = b"[[1735689600,99,104,101,103,0.123456789123456789]]"
    mock_pages(monkeypatch, (200, body, {}))

    candles = coinbase.fetch_candles("BTC-USD", "1m", start=START, end=START + timedelta(minutes=1))

    assert candles[0].volume == Decimal("0.123456789123456789")


def test_candle_limit_corresponds_to_aligned_historical_windows():
    start, end = coinbase.closed_candle_range("5m", 3, START + timedelta(minutes=22))
    assert start == START + timedelta(minutes=5)
    assert end == START + timedelta(minutes=20)
    with pytest.raises(ValueError, match="Unsupported interval"):
        coinbase.closed_candle_range("2m", 3, START)


@pytest.mark.parametrize(
    "status,body,message",
    [
        (400, {"message": "request rejected"}, "400"),
        (500, {"message": "server error"}, "500"),
        (200, b"not JSON", "invalid JSON"),
        (200, {"message": "wrong shape"}, "unexpected payload"),
    ],
)
def test_fetch_trades_reports_http_and_payload_errors(monkeypatch, status, body, message):
    mock_pages(monkeypatch, (status, body, {}))
    with pytest.raises(coinbase.ExchangeError, match=message):
        coinbase.fetch_trades(limit=1)


def test_fetch_trades_reports_request_timeout(monkeypatch):
    def get(*args, **kwargs):
        raise requests.Timeout("read timed out")

    monkeypatch.setattr(coinbase.requests, "get", get)
    with pytest.raises(coinbase.ExchangeError, match="read timed out"):
        coinbase.fetch_trades(limit=1)


def test_rate_limit_respects_retry_after_and_recovers(monkeypatch):
    calls = mock_pages(
        monkeypatch,
        (429, {}, {"Retry-After": "2"}),
        (200, [trade_row(1)], {}),
    )
    waits = []
    monkeypatch.setattr(coinbase, "sleep", waits.append)

    assert coinbase.fetch_trades(limit=1)[0].trade_id == 1
    assert waits == [2]
    assert len(calls) == 2


def test_rate_limit_stops_after_bounded_retries(monkeypatch):
    calls = mock_pages(monkeypatch, *((429, {}, {}),) * 3)
    waits = []
    monkeypatch.setattr(coinbase, "sleep", waits.append)

    with pytest.raises(coinbase.ExchangeError, match="HTTP 429"):
        coinbase.fetch_trades(limit=1)

    assert waits == [1, 2]
    assert len(calls) == 3
