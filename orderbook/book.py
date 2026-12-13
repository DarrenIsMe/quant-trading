"""Exchange-independent Level 2 order book and derived metrics."""

from collections.abc import Iterable
from dataclasses import dataclass
from decimal import Decimal

Level = tuple[Decimal, Decimal]
Change = tuple[str, Decimal, Decimal]
ZERO = Decimal(0)


@dataclass(frozen=True)
class DepthLevel:
    price: Decimal
    quantity: Decimal
    cumulative: Decimal


@dataclass(frozen=True)
class BookMetrics:
    bids: tuple[DepthLevel, ...]
    asks: tuple[DepthLevel, ...]
    imbalance: Decimal | None

    @property
    def best_bid(self) -> Decimal | None:
        return self.bids[0].price if self.bids else None

    @property
    def best_ask(self) -> Decimal | None:
        return self.asks[0].price if self.asks else None

    @property
    def spread(self) -> Decimal | None:
        if self.best_bid is None or self.best_ask is None:
            return None
        return self.best_ask - self.best_bid

    @property
    def mid_price(self) -> Decimal | None:
        if self.best_bid is None or self.best_ask is None:
            return None
        return (self.best_bid + self.best_ask) / 2

    @property
    def spread_bps(self) -> Decimal | None:
        spread, mid_price = self.spread, self.mid_price
        if spread is None or mid_price is None:
            return None
        return spread / mid_price * 10_000

    @property
    def bid_liquidity(self) -> Decimal:
        return self.bids[-1].cumulative if self.bids else ZERO

    @property
    def ask_liquidity(self) -> Decimal:
        return self.asks[-1].cumulative if self.asks else ZERO


def _validate_level(price: Decimal, quantity: Decimal) -> None:
    if not isinstance(price, Decimal) or not price.is_finite() or price <= 0:
        raise ValueError("Price must be a positive finite Decimal")
    if not isinstance(quantity, Decimal) or not quantity.is_finite() or quantity < 0:
        raise ValueError("Quantity must be a non-negative finite Decimal")


def _snapshot_side(levels: Iterable[Level]) -> dict[Decimal, Decimal]:
    side = {}
    for price, quantity in levels:
        _validate_level(price, quantity)
        if price in side:
            raise ValueError(f"Duplicate snapshot price {price}")
        side[price] = quantity
    return {price: quantity for price, quantity in side.items() if quantity}


def _depth(
    side: dict[Decimal, Decimal], count: int, *, descending: bool
) -> tuple[DepthLevel, ...]:
    cumulative = ZERO
    result = []
    for price in sorted(side, reverse=descending)[:count]:
        quantity = side[price]
        cumulative += quantity
        result.append(DepthLevel(price, quantity, cumulative))
    return tuple(result)


class OrderBook:
    """Store the current resting quantity at each price on each side."""

    def __init__(self) -> None:
        self._bids: dict[Decimal, Decimal] = {}
        self._asks: dict[Decimal, Decimal] = {}

    def load_snapshot(self, bids: Iterable[Level], asks: Iterable[Level]) -> None:
        """Validate both sides before replacing the existing book."""
        new_bids = _snapshot_side(bids)
        new_asks = _snapshot_side(asks)
        self._bids, self._asks = new_bids, new_asks

    def apply_changes(self, changes: Iterable[Change]) -> None:
        """Apply a validated batch in message order."""
        batch = list(changes)
        for side, price, quantity in batch:
            if side not in ("bid", "ask"):
                raise ValueError(f"Unknown book side {side!r}")
            _validate_level(price, quantity)

        for side, price, quantity in batch:
            levels = self._bids if side == "bid" else self._asks
            if quantity == 0:
                levels.pop(price, None)
            else:
                levels[price] = quantity

    def metrics(self, levels: int, imbalance_levels: int) -> BookMetrics:
        """Return an immutable view with independently selected top-N imbalance."""
        if levels < 1 or imbalance_levels < 1:
            raise ValueError("Level counts must be positive")
        count = max(levels, imbalance_levels)
        bids = _depth(self._bids, count, descending=True)
        asks = _depth(self._asks, count, descending=False)

        bid_size = sum((level.quantity for level in bids[:imbalance_levels]), ZERO)
        ask_size = sum((level.quantity for level in asks[:imbalance_levels]), ZERO)
        total = bid_size + ask_size
        imbalance = (bid_size - ask_size) / total if total else None

        return BookMetrics(bids[:levels], asks[:levels], imbalance)
