"""Immutable orders, executions and per-submission results."""

from dataclasses import dataclass
from datetime import datetime
from decimal import Context, Decimal, localcontext
from typing import Literal

from market_data.models import Trade

Side = Literal["buy", "sell"]
OrderType = Literal["market", "limit"]
OrderStatus = Literal["resting", "partially_filled", "filled", "cancelled"]
ZERO = Decimal(0)
ARITHMETIC = Context(prec=40)


@dataclass(frozen=True)
class Order:
    order_id: str
    symbol: str
    side: Side
    order_type: OrderType
    submitted_at: datetime
    sequence: int
    original_quantity: Decimal
    remaining_quantity: Decimal
    limit_price: Decimal | None
    status: OrderStatus = "resting"
    filled_quantity: Decimal = ZERO
    cancelled_quantity: Decimal = ZERO


@dataclass(frozen=True)
class Execution:
    trade_id: int
    symbol: str
    maker_order_id: str
    taker_order_id: str
    price: Decimal
    quantity: Decimal
    aggressor_side: Side
    timestamp: datetime

    def as_market_trade(self) -> Trade:
        """Adapt a fill for use in a separate, simulated market data stream."""
        return Trade(
            trade_id=self.trade_id,
            symbol=self.symbol,
            timestamp=self.timestamp,
            price=self.price,
            quantity=self.quantity,
            aggressor_side=self.aggressor_side,
        )


@dataclass(frozen=True)
class QueuedOrder:
    order: Order
    position: int


@dataclass(frozen=True)
class ExecutionSummary:
    executed_quantity: Decimal
    remaining_quantity: Decimal
    cancelled_quantity: Decimal
    reference_price: Decimal | None
    vwap: Decimal | None
    slippage: Decimal | None
    execution_count: int
    price_levels_traded: int
    price_levels_consumed: int


@dataclass(frozen=True)
class Submission:
    """An immutable report of what happened on arrival."""

    order: Order
    executions: tuple[Execution, ...]
    summary: ExecutionSummary


def summarize_execution(
    order: Order,
    executions: tuple[Execution, ...],
    reference_price: Decimal | None,
    levels_consumed: int,
) -> ExecutionSummary:
    """Measure the incoming order against the pre-submission opposite quote."""
    vwap = slippage = None
    with localcontext(ARITHMETIC):
        if executions:
            notional = sum((fill.price * fill.quantity for fill in executions), ZERO)
            vwap = notional / order.filled_quantity
            if reference_price is not None:
                slippage = vwap - reference_price if order.side == "buy" else reference_price - vwap

    return ExecutionSummary(
        executed_quantity=order.filled_quantity,
        remaining_quantity=order.remaining_quantity,
        cancelled_quantity=order.cancelled_quantity,
        reference_price=reference_price,
        vwap=vwap,
        slippage=slippage,
        execution_count=len(executions),
        price_levels_traded=len({fill.price for fill in executions}),
        price_levels_consumed=levels_consumed,
    )
