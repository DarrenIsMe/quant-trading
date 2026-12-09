"""Adapt the original OHLCV calculation to full UTC trade timestamps."""

from collections.abc import Iterable
from datetime import UTC, datetime
from itertools import groupby

from market_data.candlestick import calculate_ohlcv
from market_data.models import Candle, Trade, as_utc, interval_delta, window_start
from market_data.validation import iter_valid_trades


def aggregate_trade_candles(
    trades: Iterable[Trade], interval: str, *, as_of: datetime | None = None
) -> list[Candle]:
    """Fold an ordered stream for one product into nonempty candle windows."""
    step = interval_delta(interval)
    as_of = datetime.now(UTC) if as_of is None else as_utc(as_of)

    def candle_key(trade):
        return trade.symbol, window_start(trade.timestamp, step)

    candles = []
    unique_trades = iter_valid_trades(trades, ignore_identical=True)
    for (symbol, opened), bucket in groupby(unique_trades, key=candle_key):
        if candles and symbol != candles[0].symbol:
            raise ValueError("Aggregate trades for one product at a time")

        # groupby streams each consecutive bucket into the original OHLCV loop.
        summary = calculate_ohlcv(
            {"price": trade.price, "quantity": trade.quantity} for trade in bucket
        )
        candles.append(
            Candle(
                symbol=symbol,
                interval=interval,
                open_time=opened,
                source="trades",
                is_closed=opened + step <= as_of,
                **summary,
            )
        )
    return candles
