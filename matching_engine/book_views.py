"""Read-only individual and aggregated views of the simulated book."""

from collections import Counter
from dataclasses import dataclass
from decimal import Decimal, localcontext

from orderbook.book import BookMetrics, DepthLevel

from matching_engine.engine import MatchingEngine
from matching_engine.models import ARITHMETIC, QueuedOrder


@dataclass(frozen=True)
class PriceLevel:
    price: Decimal
    quantity: Decimal
    order_count: int
    cumulative: Decimal


@dataclass(frozen=True)
class BookViews:
    buy_orders: tuple[QueuedOrder, ...]
    sell_orders: tuple[QueuedOrder, ...]
    bids: tuple[PriceLevel, ...]
    asks: tuple[PriceLevel, ...]
    metrics: BookMetrics


def _with_order_counts(
    levels: tuple[DepthLevel, ...], orders: tuple[QueuedOrder, ...]
) -> tuple[PriceLevel, ...]:
    counts = Counter(entry.order.limit_price for entry in orders)
    return tuple(
        PriceLevel(level.price, level.quantity, counts[level.price], level.cumulative)
        for level in levels
    )


def read_book_views(engine: MatchingEngine) -> BookViews:
    """Project one resting book into both views, without changing the engine."""
    buy_orders = engine.resting_orders("buy")
    sell_orders = engine.resting_orders("sell")

    # The order count bounds the number of distinct prices, so this includes every level.
    levels = max(1, len(buy_orders), len(sell_orders))
    with localcontext(ARITHMETIC):
        metrics = engine.level2().metrics(levels, imbalance_levels=1)
    return BookViews(
        buy_orders, sell_orders,
        _with_order_counts(metrics.bids, buy_orders),
        _with_order_counts(metrics.asks, sell_orders),
        metrics,
    )
