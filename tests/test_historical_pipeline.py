from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from market_data.__main__ import main
from market_data.aggregation import aggregate_trade_candles
from market_data.models import Candle, Trade
from market_data.storage import read_candles, read_trades, write_candles, write_trades
from market_data.validation import validate_candles, validate_trades

# Synthetic records with small values so expected OHLCV can be checked by hand.
START = datetime(2025, 1, 1, 23, 59, tzinfo=UTC)
MINUTE = timedelta(minutes=1)
SECOND = timedelta(seconds=1)


def trade(trade_id=1, timestamp=START, *, price="100", quantity="0.1", symbol="BTC-USD"):
    return Trade(trade_id, symbol, timestamp, Decimal(price), Decimal(quantity), "buy")


def historical_candle(open_time=START, *, is_closed=True):
    return Candle(
        symbol="BTC-USD",
        interval="1m",
        open_time=open_time,
        open=Decimal("101.50"),
        high=Decimal("103.75"),
        low=Decimal("99.25"),
        close=Decimal("102.1"),
        volume=Decimal("1.12345678"),
        source="coinbase",
        is_closed=is_closed,
    )


def test_utc_aggregation_crosses_dates_and_uses_half_open_buckets():
    trades = [
        trade(price="101"),
        trade(2, START + 10 * SECOND, price="106", quantity="0.2"),
        trade(3, START + 59 * SECOND, price="98", quantity="0.3"),
        trade(4, START + MINUTE, price="102", quantity="0.125"),
        trade(5, START + timedelta(days=1), price="99"),
    ]
    candles = aggregate_trade_candles(iter(trades), "1m", as_of=START + timedelta(days=2))

    assert [candle.open_time for candle in candles] == [
        START,
        START + MINUTE,
        START + timedelta(days=1),
    ]
    first, second, _ = candles
    assert (first.open, first.high, first.low, first.close) == (101, 106, 98, 98)
    assert first.volume == Decimal("0.6")
    assert second.open == second.close == Decimal("102")
    assert second.volume == Decimal("0.125")


def test_aggregation_skips_exact_duplicates_and_uses_trade_id_order_for_ties():
    first = trade(3, price="102")
    second = trade(4, price="101", quantity="0.2")

    candle, = aggregate_trade_candles([first, second, first], "1m", as_of=START + MINUTE)

    assert candle.open == Decimal("102")
    assert candle.close == Decimal("101")
    assert candle.volume == Decimal("0.3")
    assert candle.is_closed
    with pytest.raises(ValueError, match="out of chronological order"):
        aggregate_trade_candles([second, first], "1m")


def test_duplicate_id_is_scoped_to_product_and_conflicts_fail():
    first = trade()
    other_product = trade(symbol="BTC-EUR")
    validate_trades([other_product, first])

    with pytest.raises(ValueError, match="Duplicate trade BTC-USD/1"):
        validate_trades([first, first])

    with pytest.raises(ValueError, match="Conflicting duplicate trade BTC-USD/1"):
        aggregate_trade_candles([first, replace(first, price=Decimal("99"))], "1m")

    with pytest.raises(ValueError, match="one product"):
        aggregate_trade_candles([other_product, first], "1m")


def test_aggregation_supports_longer_windows_and_marks_a_window_still_open():
    window = START - 4 * MINUTE
    candle, = aggregate_trade_candles([trade()], "5m", as_of=START + 50 * SECOND)

    assert candle.open_time == window
    assert candle.interval == "5m"
    assert candle.source == "trades"
    assert not candle.is_closed
    warnings = validate_candles([candle], as_of=START + 5 * MINUTE)
    assert any("unclosed at capture" in warning for warning in warnings)
    assert any("Trade coverage is unverified" in warning for warning in warnings)
    assert aggregate_trade_candles([], "5m") == []


@pytest.mark.parametrize(
    "change, message",
    [
        ({"price": Decimal("0")}, "Trade price"),
        ({"price": Decimal("NaN")}, "Trade price"),
        ({"quantity": Decimal("-1")}, "Trade quantity"),
        ({"quantity": Decimal("Infinity")}, "Trade quantity"),
        ({"timestamp": START.replace(tzinfo=None)}, "UTC timestamp"),
        ({"trade_id": 0}, "Trade ID"),
    ],
)
def test_validation_rejects_invalid_trades(change, message):
    with pytest.raises(ValueError, match=message):
        validate_trades([replace(trade(), **change)])


def test_trade_validation_requires_chronological_order():
    with pytest.raises(ValueError, match="out of chronological order"):
        validate_trades([trade(2, START + SECOND), trade(1)])


def test_candle_validation_warns_about_gaps_and_unclosed_windows():
    first = historical_candle()
    later = historical_candle(START + 3 * MINUTE)

    warnings = validate_candles([first, later], as_of=START + 3 * MINUTE + SECOND)

    assert any("2 missing intervals" in warning for warning in warnings)
    assert any("unclosed" in warning for warning in warnings)


@pytest.mark.parametrize(
    "change, message",
    [
        ({"high": Decimal("101")}, "Invalid OHLC"),
        ({"volume": Decimal("-1")}, "Candle volume"),
        ({"open_time": START + SECOND}, "off the 1m grid"),
    ],
)
def test_candle_validation_rejects_invalid_rows(change, message):
    with pytest.raises(ValueError, match=message):
        validate_candles([replace(historical_candle(), **change)])


def test_candle_validation_rejects_duplicate_and_reversed_windows():
    first = historical_candle()
    second = historical_candle(START + MINUTE)
    with pytest.raises(ValueError, match="Duplicate candle"):
        validate_candles([first, first])
    with pytest.raises(ValueError, match="out of chronological order"):
        validate_candles([second, first])


def test_csv_round_trips_utc_decimals_and_completion_flag(tmp_path):
    trades = [trade(quantity="0.00000001", price="123.45678901")]
    candles = [historical_candle(is_closed=False)]
    trade_path = tmp_path / "trades.csv"
    candle_path = tmp_path / "candles.csv"

    write_trades(trade_path, trades)
    write_candles(candle_path, candles)

    assert read_trades(trade_path) == trades
    assert read_candles(candle_path) == candles
    assert "2025-01-01T23:59:00Z" in trade_path.read_text(encoding="utf-8")
    assert read_trades(trade_path)[0].timestamp.tzinfo is UTC


def test_csv_reports_missing_columns_and_values(tmp_path):
    path = tmp_path / "trades.csv"
    path.write_text("trade_id,symbol\n1,BTC-USD\n", encoding="utf-8")
    with pytest.raises(ValueError, match="Expected these CSV columns"):
        read_trades(path)

    path.write_text(
        "trade_id,symbol,timestamp,price,quantity,aggressor_side\n"
        "1,BTC-USD,2025-01-01T23:59:00Z,100,,buy\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="line 2: Expected a value"):
        read_trades(path)


def test_failed_csv_write_preserves_existing_dataset(tmp_path):
    path = tmp_path / "trades.csv"
    write_trades(path, [trade()])
    original = path.read_bytes()

    def interrupted_trades():
        yield trade(2)
        raise OSError("interrupted")

    with pytest.raises(OSError, match="interrupted"):
        write_trades(path, interrupted_trades())

    assert path.read_bytes() == original
    assert list(tmp_path.iterdir()) == [path]


def test_local_cli_aggregates_validates_and_charts_without_network(tmp_path, capsys):
    trade_path = tmp_path / "trades.csv"
    candle_path = tmp_path / "candles.csv"
    chart_path = tmp_path / "chart.png"
    write_trades(trade_path, [trade(), trade(2, START + MINUTE, price="99")])

    assert main(["validate", "trades", str(trade_path)]) == 0
    assert main(["aggregate", "--input", str(trade_path), "--output", str(candle_path)]) == 0
    assert main(["validate", "candles", str(candle_path)]) == 0
    assert main(["chart", "--input", str(candle_path), "--output", str(chart_path)]) == 0
    assert chart_path.read_bytes().startswith(b"\x89PNG\r\n\x1a\n")
    assert "Trade coverage is unverified" in capsys.readouterr().err


def test_cli_reports_api_failure_without_creating_dataset(tmp_path, monkeypatch, capsys):
    from market_data import __main__ as cli

    def unavailable(*args, **kwargs):
        raise cli.ExchangeError("exchange unavailable")

    monkeypatch.setattr(cli, "fetch_trades", unavailable)
    path = tmp_path / "trades.csv"
    assert main(["trades", "--output", str(path)]) == 1
    assert "Error: exchange unavailable" in capsys.readouterr().err
    assert not path.exists()
