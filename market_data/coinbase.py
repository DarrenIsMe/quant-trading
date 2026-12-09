"""Public Coinbase Exchange REST ingestion for trades and candles."""

from collections.abc import Mapping
from datetime import UTC, datetime
from decimal import Decimal
from email.utils import parsedate_to_datetime
from math import isfinite
from time import sleep

import requests

from market_data.models import (
    Candle,
    Trade,
    as_utc,
    decimal_value,
    interval_delta,
    normalize_symbol,
    parse_utc,
    window_start,
)
from market_data.validation import record_trade, trade_order, validate_candle, validate_trade

BASE_URL = "https://api.exchange.coinbase.com/products"
TRADE_PAGE_SIZE = 1000
# Leave room for an inclusive end timestamp within Coinbase's 300-candle cap.
CANDLE_PAGE_WINDOWS = 299
PAGE_DELAY = 0.125


class ExchangeError(RuntimeError):
    """The exchange request or response could not be used."""


def _retry_delay(header: str | None, fallback: int) -> float:
    if header is None:
        return fallback
    try:
        return max(0, int(header))
    except ValueError:
        try:
            retry_at = as_utc(parsedate_to_datetime(header))
        except (ValueError, TypeError):
            return fallback
        return max(0, (retry_at - datetime.now(UTC)).total_seconds())


def _get_page(
    symbol: str, endpoint: str, params: dict, timeout: float
) -> tuple[list, Mapping[str, str]]:
    if timeout <= 0 or not isfinite(timeout):
        raise ValueError("Request timeout must be finite and positive")

    for attempt in range(3):
        try:
            response = requests.get(f"{BASE_URL}/{symbol}/{endpoint}", params=params, timeout=timeout)
            if response.status_code != 429:
                response.raise_for_status()
                break
        except requests.RequestException as error:
            raise ExchangeError(f"Coinbase {symbol} {endpoint} failed: {error}") from error

        delay = _retry_delay(response.headers.get("Retry-After"), fallback=2**attempt)
        if attempt == 2 or delay > 10:
            raise ExchangeError(f"Coinbase {endpoint} rate limit (HTTP 429). Retry later.")
        sleep(max(PAGE_DELAY, delay))

    try:
        rows = response.json(parse_float=Decimal)
    except ValueError as error:
        raise ExchangeError(f"Coinbase {symbol} {endpoint} returned invalid JSON") from error
    if not isinstance(rows, list):
        raise ExchangeError(f"Coinbase {symbol} {endpoint} returned an unexpected payload")
    return rows, response.headers


def normalize_trade(symbol: str, row: dict) -> Trade:
    try:
        # Coinbase reports the resting maker's side. The aggressor is opposite.
        aggressor = {"buy": "sell", "sell": "buy"}[row["side"]]
        trade = Trade(
            trade_id=row["trade_id"],
            symbol=normalize_symbol(symbol),
            timestamp=parse_utc(row["time"]),
            price=decimal_value(row["price"]),
            quantity=decimal_value(row["size"]),
            aggressor_side=aggressor,
        )
        validate_trade(trade)
    except (KeyError, TypeError, ValueError) as error:
        raise ExchangeError(f"Invalid Coinbase trade record for {symbol}: {error}") from error
    return trade


def normalize_candle(symbol: str, interval: str, row: list, *, as_of: datetime) -> Candle:
    try:
        if not isinstance(row, (list, tuple)) or len(row) != 6 or type(row[0]) is not int:
            raise ValueError("Expected [Unix seconds, low, high, open, close, volume]")
        timestamp, low, high, open_price, close, volume = row
        open_time = datetime.fromtimestamp(timestamp, UTC)
        candle = Candle(
            symbol=normalize_symbol(symbol),
            interval=interval,
            open_time=open_time,
            open=decimal_value(open_price),
            high=decimal_value(high),
            low=decimal_value(low),
            close=decimal_value(close),
            volume=decimal_value(volume),
            source="coinbase",
            is_closed=open_time + interval_delta(interval) <= as_utc(as_of),
        )
        validate_candle(candle)
    except (OSError, OverflowError, TypeError, ValueError) as error:
        raise ExchangeError(f"Invalid Coinbase candle record for {symbol}: {error}") from error
    return candle


def fetch_trades(symbol: str = "BTC-USD", *, limit: int = 1000, timeout: float = 10) -> list[Trade]:
    """Fetch up to limit unique trades and return them oldest first."""
    symbol = normalize_symbol(symbol)
    if type(limit) is not int or limit < 1:
        raise ValueError("Trade limit must be a positive integer")

    trades = {}
    cursors = set()
    after = None
    while len(trades) < limit:
        params = {"limit": min(TRADE_PAGE_SIZE, limit - len(trades))}
        if after:
            params["after"] = after
            sleep(PAGE_DELAY)
        rows, headers = _get_page(symbol, "trades", params, timeout)
        if not rows:
            break

        previous_count = len(trades)
        for row in rows:
            record_trade(trades, normalize_trade(symbol, row))

        after = headers.get("CB-AFTER")
        if len(trades) >= limit or not after:
            break
        if after in cursors or len(trades) == previous_count:
            raise ExchangeError("Coinbase trade pagination made no progress")
        cursors.add(after)

    return sorted(trades.values(), key=trade_order)[-limit:]


def closed_candle_range(
    interval: str, limit: int, end: datetime | None = None
) -> tuple[datetime, datetime]:
    """Return an aligned half-open range of limit completed candle windows."""
    if type(limit) is not int or limit < 1:
        raise ValueError("Candle limit must be a positive integer")
    now = datetime.now(UTC)
    step = interval_delta(interval)
    cutoff = now if end is None else min(as_utc(end), now)
    end = window_start(cutoff, step)
    return end - limit * step, end


def fetch_candles(
    symbol: str, interval: str, *, start: datetime, end: datetime, timeout: float = 10
) -> list[Candle]:
    """Page through a UTC range and return completed candles in ascending order."""
    symbol = normalize_symbol(symbol)
    step = interval_delta(interval)
    start, end = as_utc(start), as_utc(end)
    now = datetime.now(UTC)
    if start >= end or start != window_start(start, step) or end != window_start(end, step):
        raise ValueError("Candle range must have aligned start and end timestamps with start < end")
    if end > window_start(now, step):
        raise ValueError("Candle range cannot include the current unclosed interval")

    candles = {}
    page_start = start
    while page_start < end:
        page_end = min(page_start + CANDLE_PAGE_WINDOWS * step, end)
        params = {
            "start": page_start.isoformat(),
            "end": page_end.isoformat(),
            "granularity": int(step.total_seconds()),
        }
        rows, _ = _get_page(symbol, "candles", params, timeout)
        for row in rows:
            candle = normalize_candle(symbol, interval, row, as_of=now)
            if page_start <= candle.open_time < page_end:
                existing = candles.get(candle.open_time)
                if existing is not None and existing != candle:
                    raise ExchangeError(f"Conflicting Coinbase candles at {candle.open_time}")
                candles[candle.open_time] = candle

        page_start = page_end
        if page_start < end:
            sleep(PAGE_DELAY)

    return [candles[opened] for opened in sorted(candles)]
