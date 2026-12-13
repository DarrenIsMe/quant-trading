from decimal import Decimal

from matching_engine import MatchingEngine
from matching_engine.demo import run_demo
from matching_engine.presentation import (
    affected_level, average_fill_price, executions_for, fill_reason, filter_orders,
    order_name, segment_widths, submission_reason,
)

D = Decimal


def test_aliases_leave_terminal_ids_and_trades_intact():
    engine, (market, _) = run_demo()
    assert order_name("ASK-HIGH") == "Sample sell 1"
    assert order_name("ORDER-7") == "Your order 7"
    assert order_name("DEMO-BUY") == "Demo buy"
    assert [fill.maker_order_id for fill in market.executions] == ["ASK-A", "ASK-B", "ASK-HIGH"]
    assert engine.get_order("ASK-HIGH").remaining_quantity == 3


def test_order_filters_use_open_quantity_and_distinct_current_statuses():
    engine, _ = run_demo()
    engine.cancel("BID-C")
    orders = engine.orders

    def ids(filter_name):
        return {order.order_id for order in filter_orders(orders, filter_name)}

    assert ids("All orders") == {order.order_id for order in orders}
    assert ids("Active") == ids("Partially filled") == {"DEMO-SELL", "ASK-HIGH"}
    assert ids("Cancelled") == {"BID-C"}
    assert "DEMO-BUY" in ids("Filled")


def test_inspection_includes_maker_and_taker_fills_with_weighted_average():
    engine, _ = run_demo()
    engine.submit("ORDER-9", "buy", "market", D(1))
    fills = executions_for(engine.trades, "DEMO-SELL")

    assert [fill.trade_id for fill in fills] == [4, 5, 6]
    assert average_fill_price(engine.get_order("DEMO-SELL"), fills) == D(99)
    assert average_fill_price(engine.get_order("DEMO-BUY"),
                              executions_for(engine.trades, "DEMO-BUY")) == D("101.25")
    assert executions_for(engine.trades, None) == engine.trades
    assert average_fill_price(engine.get_order("BID-C"), ()) is None


def test_quantity_bars_fit_exactly_and_liquidity_uses_common_scale():
    assert segment_widths((D(1), D(1), D(1)), D(3), 46) == (15, 16, 15)
    assert segment_widths((D(5),), D(10), 46) == (23,)
    assert segment_widths((D(0),), D(0), 46) == (0,)


def test_demo_explanations_follow_price_priority_and_fifo():
    _, (market, limit) = run_demo()
    first, second, third = market.executions

    assert "best available price" in fill_reason(first)
    assert "FIFO" in fill_reason(second, first)
    assert "next best price" in fill_reason(third, second)
    assert "Sample sell 1" in fill_reason(third, second)
    assert affected_level(first) == ("sell", D(101))
    assert affected_level(limit.executions[0]) == ("buy", D(99))
    assert "remaining 1 joined the queue at 99" in submission_reason(limit)
    assert "Filled all 4" in submission_reason(market)


def test_submissions_explain_price_rejection_and_market_remainder():
    engine = MatchingEngine()
    ask = engine.submit("ask", "sell", "limit", D(2), D(101))
    bid = engine.submit("bid", "buy", "limit", D(2), D(100))
    market = engine.submit("take", "buy", "market", D(5))
    empty = engine.submit("empty", "buy", "market", D(1))

    assert "No orders were available" in submission_reason(ask)
    assert "outside the limit" in submission_reason(bid)
    assert "Filled 2, then cancelled 3" in submission_reason(market)
    assert "Cancelled all 1" in submission_reason(empty)
