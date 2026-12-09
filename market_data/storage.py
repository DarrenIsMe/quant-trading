"""Read and write the pipeline's UTF-8 CSV files."""

import csv
from dataclasses import asdict, fields
from pathlib import Path
from tempfile import NamedTemporaryFile

from market_data.models import Candle, Trade, decimal_value, parse_utc


def _write_csv(path, record_type, records, timestamp_field):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    columns = [field.name for field in fields(record_type)]
    temporary_path = None
    try:
        with NamedTemporaryFile(
            mode="w", encoding="utf-8", newline="", dir=path.parent, delete=False
        ) as temporary:
            temporary_path = Path(temporary.name)
            writer = csv.DictWriter(temporary, fieldnames=columns)
            writer.writeheader()
            for record in records:
                row = asdict(record)
                row[timestamp_field] = row[timestamp_field].isoformat().replace("+00:00", "Z")
                writer.writerow(row)
        # Keep an existing dataset intact if writing the replacement fails.
        temporary_path.replace(path)
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)


def _read_csv(path, record_type, parse_row):
    required = {field.name for field in fields(record_type)}
    records = []
    with Path(path).open(encoding="utf-8-sig", newline="") as file:
        reader = csv.DictReader(file, strict=True)
        try:
            columns = reader.fieldnames or []
            if set(columns) != required or len(columns) != len(required):
                raise ValueError(f"Expected these CSV columns: {', '.join(sorted(required))}")
            for row in reader:
                if None in row or not all(row.values()):
                    raise ValueError("Expected a value in every CSV column")
                records.append(parse_row(row))
        except (csv.Error, ValueError) as error:
            raise ValueError(f"{path}, line {reader.line_num}: {error}") from error
    return records


def write_trades(path, trades):
    _write_csv(path, Trade, trades, "timestamp")


def write_candles(path, candles):
    _write_csv(path, Candle, candles, "open_time")


def _parse_trade(row):
    return Trade(
        trade_id=int(row["trade_id"]),
        symbol=row["symbol"],
        timestamp=parse_utc(row["timestamp"]),
        price=decimal_value(row["price"]),
        quantity=decimal_value(row["quantity"]),
        aggressor_side=row["aggressor_side"],
    )


def read_trades(path):
    return _read_csv(path, Trade, _parse_trade)


def _parse_candle(row):
    is_closed = row["is_closed"].lower()
    if is_closed not in ("true", "false"):
        raise ValueError("is_closed must be true or false")
    return Candle(
        symbol=row["symbol"],
        interval=row["interval"],
        open_time=parse_utc(row["open_time"]),
        open=decimal_value(row["open"]),
        high=decimal_value(row["high"]),
        low=decimal_value(row["low"]),
        close=decimal_value(row["close"]),
        volume=decimal_value(row["volume"]),
        source=row["source"],
        is_closed=is_closed == "true",
    )


def read_candles(path):
    return _read_csv(path, Candle, _parse_candle)
