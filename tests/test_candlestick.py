import pytest

from market_data.candlestick import aggregate_candles, calculate_ohlcv


def test_calculate_ohlcv_uses_first_last_and_price_extremes():
    trades = [
        {"price": 100, "quantity": 0.5},
        {"price": 105, "quantity": 1},
        {"price": 98, "quantity": 0.25},
        {"price": 101, "quantity": 0.25},
    ]

    assert calculate_ohlcv(iter(trades)) == {
        "open": 100,
        "high": 105,
        "low": 98,
        "close": 101,
        "volume": 2,
    }


def test_aggregate_candles_combines_trades_within_one_minute():
    trades = [
        {"timestamp": "10:00:01", "price": 100, "quantity": 1},
        {"timestamp": "10:00:10", "price": 105, "quantity": 2},
        {"timestamp": "10:00:30", "price": 98, "quantity": 0.5},
        {"timestamp": "10:00:59", "price": 101, "quantity": 0.5},
    ]

    assert aggregate_candles(trades) == {
        "10:00": {"open": 100, "high": 105, "low": 98, "close": 101, "volume": 4},
    }


def test_aggregate_candles_separates_minutes_and_omits_gaps():
    trades = [
        {"timestamp": "10:59:59", "price": 100, "quantity": 1},
        {"timestamp": "11:00:00", "price": 105, "quantity": 2},
        {"timestamp": "11:00:01", "price": 103, "quantity": 1},
        {"timestamp": "11:02:00", "price": 101, "quantity": 1},
    ]

    assert aggregate_candles(iter(trades)) == {
        "10:59": {"open": 100, "high": 100, "low": 100, "close": 100, "volume": 1},
        "11:00": {"open": 105, "high": 105, "low": 103, "close": 103, "volume": 3},
        "11:02": {"open": 101, "high": 101, "low": 101, "close": 101, "volume": 1},
    }


def test_single_trade_sets_all_prices_and_volume():
    trades = [{"timestamp": "00:00:00", "price": 100, "quantity": 0.25}]
    expected = {"open": 100, "high": 100, "low": 100, "close": 100, "volume": 0.25}

    assert calculate_ohlcv(trades) == expected
    assert aggregate_candles(trades) == {"00:00": expected}


def test_empty_input_returns_empty_dicts():
    assert calculate_ohlcv([]) == {}
    assert aggregate_candles([]) == {}


def test_equal_prices_keep_all_price_fields_equal():
    trades = [
        {"timestamp": "10:00:01", "price": 100, "quantity": 1.25},
        {"timestamp": "10:00:02", "price": 100, "quantity": 2},
    ]
    expected = {"open": 100, "high": 100, "low": 100, "close": 100, "volume": 3.25}

    assert calculate_ohlcv(trades) == expected
    assert aggregate_candles(trades) == {"10:00": expected}


def test_floating_point_volume():
    trades = [
        {"timestamp": "10:00:01", "price": 100, "quantity": 0.1},
        {"timestamp": "10:00:02", "price": 101, "quantity": 0.2},
    ]

    assert calculate_ohlcv(trades)["volume"] == pytest.approx(0.3)
    assert aggregate_candles(trades)["10:00"]["volume"] == pytest.approx(0.3)


@pytest.mark.parametrize(
    "trade",
    [
        {"quantity": 1, "timestamp": "10:00:00", "price": 100},
        {"timestamp": "10:00:00", "price": 100, "quantity": 1, "trade_id": "example"},
    ],
)
def test_aggregate_candles_reads_fields_by_name(trade):
    assert aggregate_candles([trade]) == {
        "10:00": {"open": 100, "high": 100, "low": 100, "close": 100, "volume": 1},
    }


def test_calculate_ohlcv_accepts_negative_one_as_the_first_price():
    trades = [
        {"price": -1, "quantity": 1},
        {"price": 2, "quantity": 2},
    ]

    assert calculate_ohlcv(trades) == {
        "open": -1,
        "high": 2,
        "low": -1,
        "close": 2,
        "volume": 3,
    }


def test_trades_with_the_same_timestamp_keep_input_order():
    trades = [
        {"timestamp": "10:00:01", "price": 105, "quantity": 1},
        {"timestamp": "10:00:01", "price": 100, "quantity": 2},
    ]
    expected = {"open": 105, "high": 105, "low": 100, "close": 100, "volume": 3}

    assert calculate_ohlcv(trades) == expected
    assert aggregate_candles(trades) == {"10:00": expected}
