"""Check market data integrity and report gaps or uncertain coverage."""

from collections.abc import Iterable, Iterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from market_data.models import Candle, Trade, as_utc, interval_delta, normalize_symbol, window_start


def _check_symbol(symbol: str) -> None:
    if not isinstance(symbol, str) or normalize_symbol(symbol) != symbol:
        raise ValueError(f"Expected a normalised product symbol, got {symbol!r}")


def _check_utc(timestamp: datetime) -> None:
    if not isinstance(timestamp, datetime) or timestamp.utcoffset() != timedelta(0):
        raise ValueError("Expected a UTC timestamp")


def _check_amount(value: Decimal, name: str, *, allow_zero: bool = False) -> None:
    if not isinstance(value, Decimal) or not value.is_finite() or value < 0:
        raise ValueError(f"{name} must be a finite decimal amount")
    if not allow_zero and value == 0:
        raise ValueError(f"{name} must be positive")


def validate_trade(trade: Trade) -> None:
    _check_symbol(trade.symbol)
    _check_utc(trade.timestamp)
    if type(trade.trade_id) is not int or trade.trade_id <= 0:
        raise ValueError("Trade ID must be a positive integer")
    _check_amount(trade.price, "Trade price")
    _check_amount(trade.quantity, "Trade quantity")
    if trade.aggressor_side not in ("buy", "sell"):
        raise ValueError("Aggressor side must be buy or sell")


def trade_order(trade: Trade) -> tuple[datetime, str, int]:
    return trade.timestamp, trade.symbol, trade.trade_id


def record_trade(seen: dict[tuple[str, int], Trade], trade: Trade) -> bool:
    """Record a product-scoped ID once and reject conflicting copies."""
    key = trade.symbol, trade.trade_id
    if key in seen:
        if seen[key] != trade:
            raise ValueError(f"Conflicting duplicate trade {trade.symbol}/{trade.trade_id}")
        return False
    seen[key] = trade
    return True


def iter_valid_trades(
    trades: Iterable[Trade], *, ignore_identical: bool = False
) -> Iterator[Trade]:
    """Check input order and IDs while yielding valid trades once."""
    seen = {}
    previous = None
    for trade in trades:
        validate_trade(trade)
        if not record_trade(seen, trade):
            if ignore_identical:
                continue
            raise ValueError(f"Duplicate trade {trade.symbol}/{trade.trade_id}")

        current = trade_order(trade)
        if previous is not None and current < previous:
            raise ValueError(f"Trade {trade.symbol}/{trade.trade_id} is out of chronological order")
        previous = current
        yield trade


def validate_trades(trades: Iterable[Trade]) -> None:
    for _ in iter_valid_trades(trades):
        pass


def validate_candle(candle: Candle) -> None:
    _check_symbol(candle.symbol)
    _check_utc(candle.open_time)
    step = interval_delta(candle.interval)
    if candle.open_time != window_start(candle.open_time, step):
        raise ValueError(f"Candle {candle.open_time} is off the {candle.interval} grid")
    for field in ("open", "high", "low", "close"):
        _check_amount(getattr(candle, field), f"Candle {field}")
    _check_amount(candle.volume, "Candle volume", allow_zero=True)
    if not candle.low <= min(candle.open, candle.close) <= max(candle.open, candle.close) <= candle.high:
        raise ValueError(f"Invalid OHLC relationships at {candle.open_time}")
    if candle.source not in ("coinbase", "trades") or type(candle.is_closed) is not bool:
        raise ValueError("Candle needs a valid source and a boolean is_closed flag")


def validate_candles(candles: Iterable[Candle], *, as_of: datetime | None = None) -> list[str]:
    """Raise on integrity errors and report missing windows or coverage warnings."""
    as_of = datetime.now(UTC) if as_of is None else as_utc(as_of)
    warnings = []
    previous = {}
    seen = set()
    unclosed = 0
    reconstructed = 0
    for candle in candles:
        validate_candle(candle)
        series = candle.symbol, candle.interval
        key = series, candle.open_time
        if key in seen:
            raise ValueError(f"Duplicate candle {candle.symbol}/{candle.interval} at {candle.open_time}")
        seen.add(key)

        step = interval_delta(candle.interval)
        last_open = previous.get(series)
        if last_open is not None:
            if candle.open_time < last_open:
                raise ValueError(f"Candle {candle.open_time} is out of chronological order")
            missing = (candle.open_time - last_open) // step - 1
            if missing:
                warnings.append(
                    f"{candle.symbol} {candle.interval} has {missing} missing intervals after "
                    f"{last_open.isoformat()} before {candle.open_time.isoformat()}"
                )
        previous[series] = candle.open_time
        if not candle.is_closed or candle.open_time + step > as_of:
            unclosed += 1
        if candle.source == "trades":
            reconstructed += 1

    if not seen:
        warnings.append("No candle rows found")
    if unclosed:
        warnings.append(f"{unclosed} candle windows were unclosed at capture or have yet to close")
    if reconstructed:
        warnings.append(f"Trade coverage is unverified for {reconstructed} reconstructed candles")
    return warnings
