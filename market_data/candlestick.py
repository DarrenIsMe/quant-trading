def calculate_ohlcv(trades):
    """Return one OHLCV summary, or an empty dict when there are no trades.

    The first and last trades in input order set the open and close.
    """
    trade_iterator = iter(trades)
    try:
        first_trade = next(trade_iterator)
    except StopIteration:
        return {}

    open_price = high = low = close = first_trade["price"]
    volume = first_trade["quantity"]

    for trade in trade_iterator:
        price = trade["price"]
        high = max(high, price)
        low = min(low, price)
        close = price
        volume += trade["quantity"]

    return {
        "open": open_price,
        "high": high,
        "low": low,
        "close": close,
        "volume": volume,
    }


def aggregate_candles(trades):
    """Return candles keyed by HH:MM for minutes that contain trades.

    Pass chronologically ordered trades from one day and instrument, with
    zero-padded HH:MM:SS timestamps. Open and close follow input order.
    """
    candles = {}
    for trade in trades:
        minute = trade["timestamp"][:5]
        price = trade["price"]
        quantity = trade["quantity"]

        if minute not in candles:
            candles[minute] = {
                "open": price,
                "close": price,
                "high": price,
                "low": price,
                "volume": quantity,
            }
            continue

        candle = candles[minute]
        candle["high"] = max(candle["high"], price)
        candle["low"] = min(candle["low"], price)
        candle["close"] = price
        candle["volume"] += quantity

    return candles


if __name__ == "__main__":
    trades = [
        {"timestamp": "10:00:01", "price": 90000, "quantity": 0.5},
        {"timestamp": "10:00:08", "price": 90020, "quantity": 0.2},
        {"timestamp": "10:00:15", "price": 89980, "quantity": 0.8},
        {"timestamp": "10:01:02", "price": 90050, "quantity": 1.2},
        {"timestamp": "10:01:45", "price": 90100, "quantity": 0.3},
        {"timestamp": "10:02:12", "price": 90080, "quantity": 0.5},
        {"timestamp": "10:02:45", "price": 90030, "quantity": 0.4}
    ]
    print(aggregate_candles(trades))
