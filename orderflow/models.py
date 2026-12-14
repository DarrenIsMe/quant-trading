"""Configuration and normalized records shared by live and replay."""

from dataclasses import asdict, dataclass, field
from datetime import datetime
from decimal import Decimal, ROUND_FLOOR

from market_data.models import Trade, decimal_value, interval_delta, normalize_symbol, parse_utc
from market_data.validation import validate_trade

ZERO = Decimal(0)
MAX_PRICE_BUCKETS = 2_048
PROFILE_CAPACITY = 25_000


@dataclass(frozen=True)
class Settings:
    symbol: str = "BTC-USD"
    interval: str = "1m"
    bucket: Decimal = Decimal("5")
    candles: int = 60
    tape: int = 300
    profile_seconds: int = 900
    heat_seconds: int = 1
    heat_samples: int = 180
    heat_depth: int = 100
    heat_range: int = 100
    recovery_limit: int = 5_000
    warmup: int = 25

    def __post_init__(self):
        object.__setattr__(self, "symbol", normalize_symbol(self.symbol))
        interval_delta(self.interval)
        if not self.bucket.is_finite() or self.bucket <= 0:
            raise ValueError("Price bucket must be a positive finite Decimal")
        for name, high in (
            ("candles", 300), ("tape", 2_000), ("profile_seconds", 86_400),
            ("heat_seconds", 60), ("heat_samples", 600), ("heat_depth", 300),
            ("heat_range", 300), ("recovery_limit", 10_000), ("warmup", 300),
        ):
            value = getattr(self, name)
            minimum = 0 if name == "warmup" else 1
            if type(value) is not int or not minimum <= value <= high:
                raise ValueError(f"{name} must be an integer in [{minimum}, {high}]")

    def metadata(self):
        return {**asdict(self), "bucket": str(self.bucket)}

    @classmethod
    def from_metadata(cls, values):
        return cls(**{**values, "bucket": decimal_value(values["bucket"])})


@dataclass(frozen=True)
class ReceivedTrade:
    trade: Trade
    received_at: datetime
    source: str = "websocket"
    receipt_ns: int | None = field(default=None, compare=False, repr=False)

    def payload(self):
        trade = self.trade
        return {
            "id": trade.trade_id, "symbol": trade.symbol, "time": trade.timestamp.isoformat(),
            "price": str(trade.price), "quantity": str(trade.quantity), "side": trade.aggressor_side,
            "received": self.received_at.isoformat(), "source": self.source,
        }

    @classmethod
    def from_payload(cls, data):
        trade = Trade(data["id"], data["symbol"], parse_utc(data["time"]), decimal_value(data["price"]),
                      decimal_value(data["quantity"]), data["side"])
        validate_trade(trade)
        if data["source"] not in ("websocket", "rest"):
            raise ValueError("Unexpected trade provenance")
        return cls(trade, parse_utc(data["received"]), data["source"])


@dataclass(frozen=True)
class BookSample:
    at: datetime
    status: str
    bids: tuple[tuple[Decimal, Decimal], ...] = ()
    asks: tuple[tuple[Decimal, Decimal], ...] = ()
    bid_truncated: bool = False
    ask_truncated: bool = False
    update_at: datetime | None = None
    last_price: Decimal | None = None
    slot_at: datetime | None = None

    def payload(self):
        return {
            "status": self.status, "bids": [[str(p), str(q)] for p, q in self.bids],
            "asks": [[str(p), str(q)] for p, q in self.asks],
            "bid_truncated": self.bid_truncated, "ask_truncated": self.ask_truncated,
            "update_at": self.update_at.isoformat() if self.update_at else None,
            "last_price": str(self.last_price) if self.last_price is not None else None,
            **({"slot_at": self.slot_at.isoformat()} if self.slot_at else {}),
        }

    @classmethod
    def from_payload(cls, at, data):
        return cls(
            at, data["status"],
            tuple((decimal_value(p), decimal_value(q)) for p, q in data["bids"]),
            tuple((decimal_value(p), decimal_value(q)) for p, q in data["asks"]),
            data["bid_truncated"], data["ask_truncated"],
            parse_utc(data["update_at"]) if data["update_at"] else None,
            decimal_value(data["last_price"]) if data.get("last_price") is not None else None,
            parse_utc(data["slot_at"]) if data.get("slot_at") else None,
        )


@dataclass(frozen=True)
class Event:
    at: datetime
    kind: str
    data: dict


def price_bucket(price: Decimal, width: Decimal) -> Decimal:
    """Use half-open price buckets [p, p + width)."""
    return (price / width).to_integral_value(rounding=ROUND_FLOOR) * width
