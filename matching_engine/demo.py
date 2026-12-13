"""Deterministic sample orders for the offline simulator."""

from decimal import Decimal

from matching_engine.engine import MatchingEngine
from matching_engine.models import Submission


def display_amount(value: Decimal | None) -> str:
    if value is None:
        return "—"
    return f"{value:.8f}".rstrip("0").rstrip(".")


def seeded_engine(symbol: str = "BTC-USD") -> MatchingEngine:
    """Load two FIFO queues and a worse price on each side."""
    engine = MatchingEngine(symbol)
    for order_id, side, quantity, price in (
        ("BID-A", "buy", "2", "99"),
        ("BID-B", "buy", "3", "99"),
        ("BID-C", "buy", "4", "98"),
        ("ASK-HIGH", "sell", "4", "102"),
        ("ASK-A", "sell", "1", "101"),
        ("ASK-B", "sell", "2", "101"),
    ):
        engine.submit(order_id, side, "limit", Decimal(quantity), Decimal(price))
    return engine


def run_demo(symbol: str = "BTC-USD") -> tuple[MatchingEngine, tuple[Submission, ...]]:
    engine = seeded_engine(symbol)
    market = engine.submit("DEMO-BUY", "buy", "market", Decimal(4))
    limit = engine.submit("DEMO-SELL", "sell", "limit", Decimal(6), Decimal(99))
    return engine, (market, limit)


def print_demo(symbol: str) -> None:
    engine, submissions = run_demo(symbol)
    print(f"SIMULATED {symbol} | deterministic sample")
    for submission in submissions:
        order, summary = submission.order, submission.summary
        print(f"\n{order.order_id}: {order.side} {order.order_type}, "
              f"qty {display_amount(order.original_quantity)}, {order.status}")
        for trade in submission.executions:
            print(f"  Fill {trade.trade_id}: {display_amount(trade.quantity)} @ "
                  f"{display_amount(trade.price)} from {trade.maker_order_id}")
        print(f"  Executed {display_amount(summary.executed_quantity)} | "
              f"Resting {display_amount(summary.remaining_quantity)} | "
              f"Cancelled {display_amount(summary.cancelled_quantity)}")
        print(f"  VWAP {display_amount(summary.vwap)} | Reference {display_amount(summary.reference_price)} | "
              f"Adverse slippage {display_amount(summary.slippage)}")
        print(f"  Fills {summary.execution_count} | Levels traded {summary.price_levels_traded} | "
              f"Levels cleared {summary.price_levels_consumed}")

    print("\nRemaining simulated liquidity")
    for side in ("buy", "sell"):
        for entry in engine.resting_orders(side):
            order = entry.order
            print(f"  {side} {display_amount(order.remaining_quantity)} @ "
                  f"{display_amount(order.limit_price)} | {order.order_id} | queue {entry.position}")
