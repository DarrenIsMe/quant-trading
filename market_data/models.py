"""Normalised records for public trades and OHLCV candles."""

import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal, InvalidOperation

INTERVAL_SECONDS = {"1m": 60, "5m": 300, "15m": 900, "1h": 3600, "6h": 21600, "1d": 86400}
EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


@dataclass(frozen=True)
class Trade:
    trade_id: int
    symbol: str
    timestamp: datetime
    price: Decimal
    quantity: Decimal
    aggressor_side: str


@dataclass(frozen=True)
class Candle:
    symbol: str
    interval: str
    open_time: datetime
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: Decimal
    source: str
    is_closed: bool


def normalize_symbol(symbol: str) -> str:
    symbol = symbol.upper()
    if not re.fullmatch(r"[A-Z0-9]+-[A-Z0-9]+", symbol):
        raise ValueError("Expected a Coinbase Exchange product such as BTC-USD")
    return symbol


def as_utc(timestamp: datetime) -> datetime:
    if not isinstance(timestamp, datetime) or timestamp.utcoffset() is None:
        raise ValueError("Timestamp must include a UTC offset")
    return timestamp.astimezone(UTC)


def parse_utc(value: str) -> datetime:
    """Parse an ISO 8601 timestamp with an explicit offset."""
    if not isinstance(value, str):
        raise ValueError("Expected a timestamp string with a UTC offset")
    return as_utc(datetime.fromisoformat(value))


def decimal_value(value: str | int | float | Decimal) -> Decimal:
    """Parse market quantities without passing strings through a float."""
    try:
        return Decimal(str(value))
    except InvalidOperation as error:
        raise ValueError(f"Invalid decimal value {value!r}") from error


def interval_delta(interval: str) -> timedelta:
    if interval not in INTERVAL_SECONDS:
        raise ValueError(f"Unsupported interval {interval!r}. Choose from {', '.join(INTERVAL_SECONDS)}")
    return timedelta(seconds=INTERVAL_SECONDS[interval])


def window_start(timestamp: datetime, step: timedelta) -> datetime:
    """Floor an aware timestamp to a fixed UTC interval since the Unix epoch."""
    elapsed = as_utc(timestamp) - EPOCH
    return EPOCH + (elapsed // step) * step
