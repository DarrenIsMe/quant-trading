"""Decode Coinbase Exchange's public Level 2 batch protocol."""

import json
from datetime import datetime
from decimal import Decimal

from market_data.models import decimal_value, parse_utc
from orderbook.book import Change, Level, OrderBook

URL = "wss://ws-feed.exchange.coinbase.com"
CHANNELS = ("level2_batch", "heartbeat")
BOOK_CHANNEL_NAMES = {"level2_batch", "level2_50"}


class ProtocolError(ValueError):
    """A message made the current stream unsafe to use."""


class SubscriptionError(ProtocolError):
    """Coinbase did not accept the requested subscription."""


def _decimal(field) -> Decimal:
    if not isinstance(field, str):
        raise ValueError("Expected Coinbase price and quantity as decimal strings")
    return decimal_value(field)


def _levels(rows) -> list[Level]:
    if not isinstance(rows, list):
        raise ValueError("Expected a price level array")
    levels = []
    for row in rows:
        if not isinstance(row, list) or len(row) != 2:
            raise ValueError("Expected [price, size] in snapshot")
        price, quantity = row
        levels.append((_decimal(price), _decimal(quantity)))
    return levels


def _changes(rows) -> list[Change]:
    if not isinstance(rows, list):
        raise ValueError("Expected a change array")
    changes = []
    sides = {"buy": "bid", "sell": "ask"}
    for row in rows:
        if not isinstance(row, list) or len(row) != 3:
            raise ValueError("Expected [side, price, size] in update")
        side, price, quantity = row
        changes.append((sides[side], _decimal(price), _decimal(quantity)))
    return changes


class CoinbaseSession:
    """Track synchronisation for a single WebSocket connection."""

    def __init__(self, symbol: str) -> None:
        self.symbol = symbol
        self.book = OrderBook()
        self.subscribed = False
        self.snapshots = 0
        self.updates = 0
        self.heartbeats = 0
        self.last_update: datetime | None = None

    @property
    def ready(self) -> bool:
        return self.subscribed and self.snapshots > 0

    def subscription(self) -> str:
        return json.dumps({
            "type": "subscribe",
            "product_ids": [self.symbol],
            "channels": list(CHANNELS),
        })

    def _confirm_channels(self, channels) -> None:
        if not isinstance(channels, list):
            raise ProtocolError("Malformed subscription acknowledgement")
        names = set()
        for channel in channels:
            if not isinstance(channel, dict):
                raise ProtocolError("Malformed channel in subscription acknowledgement")
            name, products = channel.get("name"), channel.get("product_ids")
            if not isinstance(name, str) or not isinstance(products, list):
                raise ProtocolError("Malformed channel in subscription acknowledgement")
            if self.symbol in products:
                names.add(name)
        if "heartbeat" not in names or names.isdisjoint(BOOK_CHANNEL_NAMES):
            raise SubscriptionError(f"Level 2 and heartbeat not confirmed for {self.symbol}")
        self.subscribed = True

    def receive(self, raw: str | bytes, received_at: datetime) -> None:
        """Apply a complete frame for the configured product."""
        try:
            message = json.loads(raw)
        except ValueError as error:
            raise ProtocolError("Invalid WebSocket JSON") from error
        if not isinstance(message, dict) or not isinstance(message.get("type"), str):
            raise ProtocolError("Expected a WebSocket message with a type")

        kind = message["type"]
        if kind == "subscriptions":
            self._confirm_channels(message.get("channels"))
            return
        if kind == "error":
            detail = message.get("message", "unknown exchange error")
            reason = message.get("reason")
            if reason:
                detail = f"{detail} ({reason})"
            if not self.subscribed:
                raise SubscriptionError(str(detail))
            raise ProtocolError(str(detail))
        if kind not in ("snapshot", "l2update", "heartbeat"):
            return

        product = message.get("product_id")
        if not isinstance(product, str) or not product:
            raise ProtocolError(f"{kind} is missing a product ID")
        if product != self.symbol:
            return

        try:
            if kind == "snapshot":
                self.book.load_snapshot(_levels(message["bids"]), _levels(message["asks"]))
                self.snapshots += 1
                self.last_update = received_at
            elif kind == "l2update":
                if not self.snapshots:
                    raise ValueError("Received a Level 2 update before the snapshot")
                parse_utc(message["time"])
                self.book.apply_changes(_changes(message["changes"]))
                self.updates += 1
                self.last_update = received_at
            else:
                parse_utc(message["time"])
                self.heartbeats += 1
        except (KeyError, TypeError, ValueError) as error:
            raise ProtocolError(f"Invalid {kind}: {error}") from error
