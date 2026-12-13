"""Single-product, single-threaded price-time matching simulator."""

from collections import deque
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal, localcontext

from market_data.models import normalize_symbol
from orderbook.book import OrderBook

from matching_engine.models import (
    ARITHMETIC,
    ZERO,
    Execution,
    Order,
    OrderStatus,
    OrderType,
    QueuedOrder,
    Side,
    Submission,
    summarize_execution,
)

SIMULATION_START = datetime(2000, 1, 1, tzinfo=UTC)
MAX_AMOUNT = Decimal("1e12")
MIN_INCREMENT = Decimal("0.00000001")


class OrderRejected(ValueError):
    """An invalid submission or cancellation left the engine unchanged."""


def _validate_amount(value: Decimal | None, field: str) -> None:
    if not isinstance(value, Decimal) or not value.is_finite() or value <= 0:
        raise OrderRejected(f"{field} must be a positive finite Decimal")
    if value >= MAX_AMOUNT or value != value.quantize(MIN_INCREMENT):
        raise OrderRejected(f"{field} allows up to 12 whole digits and 8 decimal places")


class MatchingEngine:
    """Match against the best opposite price and the oldest order there."""

    def __init__(self, symbol: str = "BTC-USD") -> None:
        self.symbol = normalize_symbol(symbol)
        self._bids: dict[Decimal, deque[str]] = {}
        self._asks: dict[Decimal, deque[str]] = {}
        self._orders: dict[str, Order] = {}
        self._trades: list[Execution] = []

    @property
    def orders(self) -> tuple[Order, ...]:
        """Return current order states in arrival order."""
        return tuple(self._orders.values())

    @property
    def trades(self) -> tuple[Execution, ...]:
        return tuple(self._trades)

    def get_order(self, order_id: str) -> Order:
        return self._orders[order_id]

    def submit(
        self, order_id: str, side: Side, order_type: OrderType, quantity: Decimal,
        limit_price: Decimal | None = None,
    ) -> Submission:
        """Validate, match immediately, then rest or cancel any remainder."""
        if not isinstance(order_id, str) or not order_id.strip():
            raise OrderRejected("Order ID must be a non-empty string")
        if order_id in self._orders:
            raise OrderRejected(f"Duplicate order ID {order_id!r}")
        if side not in ("buy", "sell"):
            raise OrderRejected("Side must be buy or sell")
        if order_type not in ("market", "limit"):
            raise OrderRejected("Order type must be market or limit")

        with localcontext(ARITHMETIC):
            _validate_amount(quantity, "Quantity")
            if order_type == "limit":
                _validate_amount(limit_price, "Limit price")
            elif limit_price is not None:
                raise OrderRejected("Market orders cannot have a limit price")

            sequence = len(self._orders) + 1
            order = Order(
                order_id=order_id,
                symbol=self.symbol,
                side=side,
                order_type=order_type,
                sequence=sequence,
                submitted_at=SIMULATION_START + timedelta(seconds=sequence),
                original_quantity=quantity,
                remaining_quantity=quantity,
                limit_price=limit_price,
            )
            return self._match(order)

    def _match(self, order: Order) -> Submission:
        is_buy = order.side == "buy"
        opposite = self._asks if is_buy else self._bids
        prices = sorted(opposite, reverse=not is_buy)
        reference_price = prices[0] if prices else None
        remaining = order.original_quantity
        executions = []
        levels_consumed = 0

        for price in prices:
            if not remaining:
                break
            if order.limit_price is not None:
                outside_limit = price > order.limit_price if is_buy else price < order.limit_price
                if outside_limit:
                    break

            queue = opposite[price]
            while queue and remaining:
                maker = self._orders[queue[0]]
                quantity = min(remaining, maker.remaining_quantity)
                remaining -= quantity
                maker_remaining = maker.remaining_quantity - quantity
                self._orders[maker.order_id] = replace(
                    maker,
                    remaining_quantity=maker_remaining,
                    filled_quantity=maker.filled_quantity + quantity,
                    status="partially_filled" if maker_remaining else "filled",
                )
                if not maker_remaining:
                    queue.popleft()

                trade = Execution(
                    trade_id=len(self._trades) + 1,
                    symbol=self.symbol,
                    maker_order_id=maker.order_id,
                    taker_order_id=order.order_id,
                    price=price,
                    quantity=quantity,
                    aggressor_side=order.side,
                    timestamp=order.submitted_at,
                )
                self._trades.append(trade)
                executions.append(trade)

            if not queue:
                del opposite[price]
                levels_consumed += 1

        filled = order.original_quantity - remaining
        cancelled = ZERO
        if not remaining:
            status: OrderStatus = "filled"
        elif order.limit_price is None:
            status = "cancelled"
            cancelled, remaining = remaining, ZERO
        else:
            status = "partially_filled" if filled else "resting"
            same_side = self._bids if is_buy else self._asks
            same_side.setdefault(order.limit_price, deque()).append(order.order_id)

        order = replace(
            order, remaining_quantity=remaining, filled_quantity=filled,
            cancelled_quantity=cancelled, status=status,
        )
        self._orders[order.order_id] = order
        fills = tuple(executions)
        return Submission(order, fills, summarize_execution(order, fills, reference_price, levels_consumed))

    def cancel(self, order_id: str) -> Order:
        """Remove a resting order and preserve its previous fills."""
        if not isinstance(order_id, str):
            raise OrderRejected("Order ID must be a string")
        order = self._orders.get(order_id)
        if order is None or not order.remaining_quantity:
            raise OrderRejected(f"No resting order with ID {order_id!r}")

        book_side = self._bids if order.side == "buy" else self._asks
        price = order.limit_price
        queue = book_side[price]
        queue.remove(order_id)
        if not queue:
            del book_side[price]

        cancelled = replace(
            order, status="cancelled", remaining_quantity=ZERO,
            cancelled_quantity=order.remaining_quantity,
        )
        self._orders[order_id] = cancelled
        return cancelled

    def resting_orders(self, side: Side) -> tuple[QueuedOrder, ...]:
        """Read one side in price-time order with one-based positions per level."""
        if side not in ("buy", "sell"):
            raise ValueError("Side must be buy or sell")
        book_side = self._bids if side == "buy" else self._asks
        return tuple(
            QueuedOrder(self._orders[order_id], position)
            for price in sorted(book_side, reverse=side == "buy")
            for position, order_id in enumerate(book_side[price], start=1)
        )

    def level2(self) -> OrderBook:
        """Sum resting orders by price into an independent Level 2 snapshot."""
        def levels(book_side):
            for price, queue in book_side.items():
                yield price, sum((self._orders[order_id].remaining_quantity for order_id in queue), ZERO)

        book = OrderBook()
        with localcontext(ARITHMETIC):
            book.load_snapshot(levels(self._bids), levels(self._asks))
        return book
