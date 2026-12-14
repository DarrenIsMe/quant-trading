"""Load one provenance-checked Coinbase dataset at a time."""

from collections import Counter
from dataclasses import dataclass
from hashlib import file_digest
from pathlib import Path

import pandas as pd

from market_data.models import Candle, decimal_value, interval_delta, normalize_symbol, parse_utc, window_start
from market_data.storage import read_candles, read_trades
from market_data.validation import record_trade, trade_order, validate_candle, validate_trade
from orderflow.models import BookSample, ReceivedTrade, ZERO
from orderflow.recording import read_events, read_manifest


@dataclass(frozen=True)
class Dataset:
    metadata: dict
    candles: pd.DataFrame
    trades: pd.DataFrame
    books: pd.DataFrame
    events: pd.DataFrame
    warnings: tuple[str, ...] = ()


CANDLE_COLUMNS = ("available_at", "candle", "coverage")
TRADE_COLUMNS = ("event_at", "receipt_at", "available_at", "sequence", "id", "price", "quantity", "side", "source")
BOOK_COLUMNS = ("slot_at", "capture_at", "available_at", "sequence", "explicit_slot", "sample", "interruption",
                "update_receipt_at", "missing_before")
EVENT_COLUMNS = ("available_at", "sequence", "kind", "status", "exchange_through", "exchange_from", "detail")


def _frame(rows, columns):
    return pd.DataFrame.from_records(rows, columns=columns)


def _hash(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def _trade_row(trade, *, receipt=None, available=None, sequence=None, source="coinbase-rest-csv"):
    return (trade.timestamp, receipt, available, sequence, trade.trade_id, float(trade.price),
            float(trade.quantity), trade.aggressor_side, source)


def _csv(path, kind):
    warnings = []
    candles, trades = [], []
    if kind == "candles":
        rows = sorted(read_candles(path), key=lambda candle: candle.open_time)
        identities = {(row.symbol, row.interval, row.source) for row in rows}
        if len(identities) != 1:
            raise ValueError("Expected one nonempty candle series with one product, interval and source")
        symbol, interval, source = next(iter(identities))
        seen = set()
        for row in rows:
            validate_candle(row)
            if row.open_time in seen:
                raise ValueError(f"Duplicate candle at {row.open_time}")
            seen.add(row.open_time)
            coverage = "incomplete" if not row.is_closed else "complete" if source == "coinbase" else "uncertain"
            candles.append((row.open_time + interval_delta(interval), row, coverage))
        warnings.append("Historical candle-close availability is assumed. Original publication/receipt times are absent.")
        metadata = {"symbol": symbol, "interval": interval, "source": source}
    else:
        rows = sorted(read_trades(path), key=trade_order)
        products = {row.symbol for row in rows}
        if len(products) != 1:
            raise ValueError("Expected trades for one nonempty product")
        seen = {}
        for row in rows:
            validate_trade(row)
            if not record_trade(seen, row):
                raise ValueError(f"Duplicate historical trade {row.trade_id}")
            trades.append(_trade_row(row))
        warnings.append("Historical trades have exchange times only. Receipt-time features and labels are unavailable.")
        metadata = {"symbol": next(iter(products)), "source": "coinbase-rest-csv", "coverage": "uncertain"}
    metadata["sha256"] = {path.name: _hash(path)}
    return metadata, candles, trades, [], [], warnings


def _validate_book(sample):
    if sample.status not in ("live", "stale"):
        raise ValueError(f"Unsupported book status {sample.status!r}")
    for levels, reverse in ((sample.bids, True), (sample.asks, False)):
        if any(not p.is_finite() or not q.is_finite() or p <= 0 or q <= 0 for p, q in levels):
            raise ValueError("Expected finite positive resting levels")
        prices = [price for price, _ in levels]
        if prices != sorted(set(prices), reverse=reverse):
            raise ValueError("Expected unique best-first prices on each side")
    if sample.bids and sample.asks and sample.bids[0][0] >= sample.asks[0][0]:
        raise ValueError("Recording contains a crossed or locked sample")


def _recording(path):
    settings, manifest = read_manifest(path)
    if manifest.get("venue") != "Coinbase Exchange":
        raise ValueError("Expected Coinbase Exchange recording provenance")
    if manifest.get("status") == "recording":
        raise ValueError("Close the recording before running research")
    candles, trades, books, events, warnings = [], [], [], [], []
    seen, slots = {}, {}
    historical_opens = set()
    signed_ws_delays = []
    statuses = Counter()
    last_available, interruption = None, 0
    step = pd.Timedelta(seconds=settings.heat_seconds).to_pytimedelta()
    clock_regressions = 0
    kinds = {"trade", "book", "history", "coverage", "connection", "anchor", "gap", "recovery", "reset_cvd", "clock"}
    for sequence, event in enumerate(read_events(path), 1):
        kind, data = event.kind, event.data
        if kind not in kinds:
            raise ValueError(f"Unknown recording event {kind!r}")
        statuses[kind] += 1
        item = ReceivedTrade.from_payload(data) if kind == "trade" else None
        sample = BookSample.from_payload(event.at, data) if kind == "book" else None
        local_time = max(event.at, item.received_at) if item else event.at
        available = max(local_time, last_available) if last_available is not None else local_time
        clock_regressions += int(available != local_time)
        last_available = available
        if item is not None:
            if item.trade.symbol != settings.symbol or not record_trade(seen, item.trade):
                raise ValueError(f"Unexpected product or duplicate recording trade {item.trade.trade_id}")
            trades.append(_trade_row(item.trade, receipt=item.received_at, available=available,
                                     sequence=sequence, source=item.source))
            if item.source == "websocket":
                signed_ws_delays.append((item.received_at - item.trade.timestamp).total_seconds() * 1000)
        elif sample is not None:
            _validate_book(sample)
            slot = sample.slot_at or window_start(sample.at, step)
            if slot != window_start(slot, step) or slot in slots and (sample.slot_at or slots[slot]):
                raise ValueError(f"Invalid or duplicate explicit sampled book slot {slot}")
            if slot in slots:
                warnings.append(f"Multiple legacy captures map to slot {slot.isoformat()}")
            slots[slot] = sample.slot_at is not None
            books.append((slot, sample.at, available, sequence, slots[slot], sample, interruption, sample.update_at))
        elif kind == "history":
            for raw in data["candles"]:
                row = Candle(settings.symbol, settings.interval, parse_utc(raw[0]),
                             *(decimal_value(value) for value in raw[1:]), "coinbase", True)
                validate_candle(row)
                if row.open_time in historical_opens:
                    raise ValueError(f"Duplicate warm-up candle {row.open_time}")
                historical_opens.add(row.open_time)
                candles.append((available, row, "uncertain"))
        elif kind in ("coverage", "connection", "anchor", "gap", "recovery"):
            status = data.get("status", "incomplete" if kind == "gap" else None)
            if kind == "gap" or kind == "connection" and status != "Live":
                interruption += 1
            through = parse_utc(data["through"]) if data.get("through") else None
            start = parse_utc(data["from"]) if data.get("from") else None
            events.append((available, sequence, kind, status, through, start,
                           data.get("detail") or data.get("reason") or ""))
    if sum(statuses.values()) != manifest.get("events") or statuses["gap"] != manifest.get("gaps"):
        raise ValueError("Recording sequence counts disagree with the manifest")
    if (path / "events.jsonl").stat().st_size != manifest.get("bytes"):
        raise ValueError("Recording file length disagrees with the manifest")
    previous = None
    book_rows = []
    for row in books:
        slot = row[0]
        skipped = max(0, (slot - previous) // step - 1) if previous else 0
        book_rows.append((*row, skipped))
        previous = max(slot, previous) if previous is not None else slot
    if clock_regressions:
        warnings.append(f"{clock_regressions} availability timestamps were clamped to file sequence order after local clock regressions.")
    warnings.append("L2 recordings contain sampled observations. Events between captures and queue positions are unavailable.")
    signed = pd.Series(signed_ws_delays, dtype=float)
    clock_audit = {
        "websocket_trade_rows": len(signed),
        "negative_clock_differences": int(signed.lt(0).sum()),
        "wall_receipt_minus_exchange_ms_p50": float(signed.median()) if len(signed) else None,
    }
    coverage = dict(Counter(row[5].status for row in book_rows))
    coverage["missing_between_slots"] = sum(row[-1] for row in book_rows)
    metadata = {
        "symbol": settings.symbol, "interval": settings.interval, "source": "orderflow-v1",
        "clock_audit": clock_audit, "book_coverage": coverage,
        "coverage": manifest.get("coverage"), "heat_seconds": settings.heat_seconds, "config": settings.metadata(),
        "manifest": manifest, "event_counts": dict(statuses),
        "sha256": {name: _hash(path / name) for name in ("manifest.json", "events.jsonl")},
    }
    return metadata, candles, trades, book_rows, events, warnings


def load_dataset(path, *, kind=None, product=None):
    """Load a Milestone 1 candle/trade CSV or a completed Milestone 4 recording directory."""
    path = Path(path)
    if path.is_dir() or kind == "recording":
        if kind not in (None, "recording"):
            raise ValueError("CSV input requires a file")
        kind = "recording"
        parts = _recording(path)
    else:
        if kind not in ("candles", "trades"):
            raise ValueError("Set kind to candles or trades for a CSV input")
        parts = _csv(path, kind)
    metadata, candles, trades, books, events, warnings = parts
    if product is not None and normalize_symbol(product) != metadata["symbol"]:
        raise ValueError(f"Requested product differs from {metadata['symbol']}")
    metadata.update(kind=kind, path=str(path), venue="Coinbase Exchange")
    return Dataset(metadata, _frame(candles, CANDLE_COLUMNS), _frame(trades, TRADE_COLUMNS),
                   _frame(books, BOOK_COLUMNS), _frame(events, EVENT_COLUMNS), tuple(warnings))


def liquidity_at(sample, price, width):
    """Coverage and exact displayed quantity in [price, price + width)."""
    if not price.is_finite() or not width.is_finite() or price < 0 or width <= 0:
        raise ValueError("Expected a finite nonnegative price and positive bucket width")
    if sample is None:
        return "missing", None
    if sample.status != "live":
        return "stale", None
    ceiling = price + width
    if (sample.bid_truncated and (not sample.bids or price < sample.bids[-1][0])
            or sample.ask_truncated and (not sample.asks or ceiling > sample.asks[-1][0])):
        return "unobserved", None
    quantity = sum((size for p, size in (*sample.bids, *sample.asks) if price <= p < ceiling), ZERO)
    return ("observed" if quantity else "zero"), quantity
