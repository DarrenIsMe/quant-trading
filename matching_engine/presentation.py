"""Formatting and education helpers for the matching engine dashboard."""

from decimal import Decimal, localcontext

from matching_engine.demo import display_amount
from matching_engine.models import (
    ARITHMETIC, ZERO, Execution, Order, Submission, summarize_execution,
)

SAMPLE_NAMES = {
    "BID-A": "Sample buy 1",
    "BID-B": "Sample buy 2",
    "BID-C": "Sample buy 3",
    "ASK-HIGH": "Sample sell 1",
    "ASK-A": "Sample sell 2",
    "ASK-B": "Sample sell 3",
}
DEMO_NAMES = {"DEMO-BUY": "Demo buy", "DEMO-SELL": "Demo sell"}
FILTERS = ("All orders", "Active", "Filled", "Partially filled", "Cancelled")
STATUS_LABELS = {
    "resting": "Resting",
    "partially_filled": "Partially filled",
    "filled": "Filled",
    "cancelled": "Cancelled",
}
GLOSSARY = {
    "Queue position": "Your place among orders at the same price. #1 is next at that price. A better price still goes first.",
    "Maker": "The resting order that supplied liquidity. Each execution uses its price.",
    "Taker": "The incoming order that immediately took liquidity from the book.",
    "Average fill price": "Total price × quantity across fills, divided by total filled quantity. Larger fills count more.",
    "Arrival slippage": "The difference between the incoming fills’ average price and the best opposite quote just before submission. Positive means a buy paid more or a sell received less. Later fills as maker are excluded.",
    "Market order": "Takes the best prices available now. Any quantity that cannot fill is cancelled.",
    "Limit order": "A buy pays at most your limit. A sell accepts at least your limit. Any unfilled amount waits at that price.",
}


def order_name(order_id: str) -> str:
    if order_id in SAMPLE_NAMES:
        return SAMPLE_NAMES[order_id]
    if order_id in DEMO_NAMES:
        return DEMO_NAMES[order_id]
    if order_id.startswith("ORDER-"):
        return f"Your order {order_id.removeprefix('ORDER-')}"
    return order_id


def filter_orders(orders: tuple[Order, ...], selection: str) -> tuple[Order, ...]:
    if selection == "All orders":
        return orders
    if selection == "Active":
        return tuple(order for order in orders if order.remaining_quantity > 0)
    status = selection.lower().replace(" ", "_")
    return tuple(order for order in orders if order.status == status)


def executions_for(trades: tuple[Execution, ...], order_id: str | None) -> tuple[Execution, ...]:
    if order_id is None:
        return trades
    return tuple(fill for fill in trades if order_id in (fill.maker_order_id, fill.taker_order_id))


def average_fill_price(order: Order, fills: tuple[Execution, ...]) -> Decimal | None:
    return summarize_execution(order, fills, None, 0).vwap


def segment_widths(amounts: tuple[Decimal, ...], total: Decimal, pixels: int) -> tuple[int, ...]:
    """Use rounded edges so adjacent quantity segments stay within the bar."""
    if not total:
        return (0,) * len(amounts)
    widths = []
    cumulative = ZERO
    previous = 0
    with localcontext(ARITHMETIC):
        for amount in amounts:
            cumulative += amount
            edge = round(cumulative / total * pixels)
            widths.append(edge - previous)
            previous = edge
    return tuple(widths)


def affected_level(fill: Execution) -> tuple[str, Decimal]:
    return ("sell" if fill.aggressor_side == "buy" else "buy"), fill.price


def fill_reason(fill: Execution, previous: Execution | None = None) -> str:
    taker, maker = order_name(fill.taker_order_id), order_name(fill.maker_order_id)
    quantity, price = display_amount(fill.quantity), display_amount(fill.price)
    if previous is None:
        reason = "This was the best available price and first order in its queue."
    elif previous.price == fill.price:
        reason = "Same price, so the next order in the FIFO queue filled."
    else:
        reason = "The earlier price ran out, so matching moved to the next best price."
    return f"Trade {fill.trade_id} · {taker} took {quantity} at {price} from {maker}. {reason}"


def submission_reason(report: Submission) -> str:
    order, summary = report.order, report.summary
    filled = display_amount(order.filled_quantity)
    remaining = display_amount(order.remaining_quantity)
    cancelled = display_amount(order.cancelled_quantity)
    if order.status == "filled":
        return f"Filled all {filled}. There was enough eligible liquidity on the other side."
    if order.status == "cancelled":
        if order.filled_quantity:
            return f"Filled {filled}, then cancelled {cancelled} when liquidity ran out. Market orders never wait in the book."
        return f"Cancelled all {cancelled}. There were no orders on the other side, and market orders cannot rest."
    price = display_amount(order.limit_price)
    if order.filled_quantity:
        return f"Filled {filled}. The remaining {remaining} joined the queue at {price} once eligible prices ran out."
    if summary.reference_price is None:
        return f"No orders were available on the other side. All {remaining} joined the queue at {price}."
    return f"The best opposite price was outside the limit. All {remaining} joined the queue at {price}."
