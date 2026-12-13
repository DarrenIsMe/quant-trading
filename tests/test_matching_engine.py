from datetime import UTC, timedelta
from decimal import Decimal, localcontext

import pytest

from market_data.aggregation import aggregate_trade_candles
from market_data.validation import validate_trades
from matching_engine import MatchingEngine, OrderRejected
from matching_engine.__main__ import main
from matching_engine.demo import run_demo

D = Decimal


@pytest.mark.parametrize(
    "side, maker_side, older_price, better_price",
    [("buy", "sell", "103", "101"), ("sell", "buy", "97", "99")],
)
def test_market_orders_take_best_price_before_older_worse_quotes(side, maker_side, older_price, better_price):
    engine = MatchingEngine()
    engine.submit("older", maker_side, "limit", D(1), D(older_price))
    engine.submit("better", maker_side, "limit", D(1), D(better_price))

    report = engine.submit("taker", side, "market", D(2))

    assert report.order.status == "filled"
    assert [fill.maker_order_id for fill in report.executions] == ["better", "older"]
    assert [fill.price for fill in report.executions] == [D(better_price), D(older_price)]
    assert all(fill.aggressor_side == side for fill in report.executions)
    assert report.summary.execution_count == report.summary.price_levels_consumed == 2
    assert report.summary.slippage == D(1)
    assert not engine.resting_orders(maker_side)


def test_equal_price_fifo_keeps_a_partially_filled_maker_at_queue_head():
    engine = MatchingEngine()
    engine.submit("first", "sell", "limit", D(2), D(101))
    engine.submit("second", "sell", "limit", D(3), D(101))

    first = engine.submit("take-1", "buy", "market", D("0.75"))
    second = engine.submit("take-2", "buy", "market", D("2.25"))

    assert [fill.maker_order_id for fill in first.executions] == ["first"]
    assert [fill.maker_order_id for fill in second.executions] == ["first", "second"]
    assert [fill.quantity for fill in second.executions] == [D("1.25"), D(1)]
    assert engine.get_order("first").status == "filled"
    assert engine.get_order("second").status == "partially_filled"
    assert engine.get_order("second").remaining_quantity == D(2)
    assert engine.resting_orders("sell")[0].position == 1
    assert second.summary.price_levels_traded == 1
    assert second.summary.price_levels_consumed == 0


def test_non_crossing_limit_rests_and_does_not_invent_execution_metrics():
    engine = MatchingEngine()
    engine.submit("ask", "sell", "limit", D(2), D(101))
    report = engine.submit("bid", "buy", "limit", D(3), D(100))

    assert report.order.status == "resting"
    assert report.order.remaining_quantity == D(3)
    assert report.summary.reference_price == D(101)
    assert report.summary.vwap is None and report.summary.slippage is None
    assert report.executions == engine.trades == ()


@pytest.mark.parametrize(
    "side, maker_side, good, limit, outside",
    [("buy", "sell", "101", "102", "103"), ("sell", "buy", "101", "100", "99")],
)
def test_crossing_limit_matches_at_maker_price_then_rests_at_its_limit(side, maker_side, good, limit, outside):
    engine = MatchingEngine()
    engine.submit("outside", maker_side, "limit", D(5), D(outside))
    engine.submit("maker", maker_side, "limit", D(1), D(good))

    report = engine.submit("cross", side, "limit", D(4), D(limit))

    assert [(fill.price, fill.quantity) for fill in report.executions] == [(D(good), D(1))]
    assert report.order.status == "partially_filled"
    assert report.order.filled_quantity == D(1)
    assert report.order.remaining_quantity == D(3)
    assert report.order.limit_price == D(limit)
    assert engine.resting_orders(side)[0].order == report.order
    assert engine.get_order("outside").remaining_quantity == D(5)
    level2 = engine.level2().metrics(5, 5)
    assert level2.best_bid < level2.best_ask


def test_limit_matches_at_equal_price_and_fully_fills():
    engine = MatchingEngine()
    engine.submit("maker", "buy", "limit", D(2), D(99))
    report = engine.submit("seller", "sell", "limit", D(2), D(99))

    assert report.order.status == "filled"
    assert report.executions[0].price == D(99)
    assert engine.resting_orders("buy") == engine.resting_orders("sell") == ()


def test_insufficient_liquidity_cancels_only_the_market_remainder():
    engine = MatchingEngine()
    engine.submit("ask", "sell", "limit", D(2), D(101))
    report = engine.submit("buy", "buy", "market", D(5))

    assert report.order.status == "cancelled"
    assert report.summary.executed_quantity == D(2)
    assert report.summary.remaining_quantity == 0
    assert report.summary.cancelled_quantity == D(3)
    assert report.summary.vwap == D(101)
    assert report.summary.slippage == 0
    assert engine.resting_orders("buy") == engine.resting_orders("sell") == ()


@pytest.mark.parametrize("side", ["buy", "sell"])
def test_market_order_on_empty_book_has_no_price_or_trades(side):
    engine = MatchingEngine()
    report = engine.submit("empty", side, "market", D(2))

    assert report.executions == ()
    assert report.order.status == "cancelled"
    assert report.summary.cancelled_quantity == 2
    assert report.summary.vwap is report.summary.slippage is report.summary.reference_price is None
    assert report.summary.execution_count == 0


def test_cancel_removes_only_resting_remainder_and_preserves_other_fifo_positions():
    engine = MatchingEngine()
    engine.submit("first", "sell", "limit", D(2), D(101))
    engine.submit("second", "sell", "limit", D(3), D(101))
    engine.submit("third", "sell", "limit", D(4), D(101))
    engine.submit("market", "buy", "market", D(1))

    cancelled = engine.cancel("first")
    assert cancelled.status == "cancelled"
    assert cancelled.filled_quantity == 1
    assert cancelled.cancelled_quantity == 1
    assert cancelled.remaining_quantity == 0
    assert [(row.order.order_id, row.position) for row in engine.resting_orders("sell")] == [
        ("second", 1), ("third", 2),
    ]
    with pytest.raises(OrderRejected, match="No resting order"):
        engine.cancel("first")
    with pytest.raises(OrderRejected, match="No resting order"):
        engine.cancel("unknown")


def test_duplicate_id_is_rejected_even_after_an_order_is_terminal():
    engine = MatchingEngine()
    first = engine.submit("original", "buy", "market", D(1))
    with pytest.raises(OrderRejected, match="Duplicate"):
        engine.submit("original", "sell", "limit", D(1), D(100))

    assert engine.orders == (first.order,)
    assert engine.trades == ()
    assert engine.submit("next", "sell", "limit", D(1), D(100)).order.sequence == 2


@pytest.mark.parametrize(
    "order_id, side, kind, quantity, price",
    [
        ("  ", "buy", "limit", D(1), D(99)),
        ("bad", "bid", "limit", D(1), D(99)),
        ("bad", "sell", "stop", D(1), D(99)),
        ("bad", "buy", "market", 1.0, None),
        ("bad", "buy", "market", D(-1), None),
        ("bad", "buy", "market", D(0), None),
        ("bad", "buy", "market", D("NaN"), None),
        ("bad", "buy", "market", D("1e-9"), None),
        ("bad", "buy", "market", D("1e12"), None),
        ("bad", "buy", "market", D(1), D(100)),
        ("bad", "buy", "limit", D(1), None),
        ("bad", "buy", "limit", D(1), D("Infinity")),
        ("bad", "buy", "limit", D(1), D(0)),
    ],
)
def test_invalid_orders_are_rejected_before_book_or_history_changes(order_id, side, kind, quantity, price):
    engine = MatchingEngine()
    maker = engine.submit("maker", "sell", "limit", D(1), D(100))

    with pytest.raises(OrderRejected):
        engine.submit(order_id, side, kind, quantity, price)

    assert engine.orders == (maker.order,)
    assert engine.resting_orders("sell")[0].order == maker.order
    assert engine.trades == ()


def test_trade_records_and_analytics_match_hand_calculated_demo():
    engine, (market, limit) = run_demo()
    assert engine.trades == market.executions + limit.executions
    assert [trade.trade_id for trade in engine.trades] == [1, 2, 3, 4, 5]
    assert all(fill.taker_order_id == "DEMO-BUY" and fill.symbol == "BTC-USD"
               for fill in market.executions)
    assert {fill.timestamp for fill in market.executions} == {market.order.submitted_at}
    assert market.order.submitted_at.tzinfo is UTC
    assert limit.order.submitted_at - market.order.submitted_at == timedelta(seconds=1)
    assert market.summary.vwap == D("101.25")
    assert market.summary.reference_price == D(101)
    assert market.summary.slippage == D("0.25")
    assert market.summary.price_levels_traded == 2
    assert market.summary.price_levels_consumed == 1
    assert limit.order.remaining_quantity == D(1)
    assert limit.summary.vwap == D(99) and limit.summary.slippage == 0

    trades = [execution.as_market_trade() for execution in engine.trades]
    validate_trades(trades)
    candle, = aggregate_trade_candles(trades, "1m")
    assert (candle.open, candle.high, candle.low, candle.close, candle.volume) == (101, 102, 99, 99, 9)


def test_level2_aggregates_orders_and_returns_a_detached_book():
    engine = MatchingEngine()
    engine.submit("one", "buy", "limit", D("0.1"), D(99))
    engine.submit("two", "buy", "limit", D("0.2"), D(99))
    engine.submit("three", "sell", "limit", D(1), D(100))

    view = engine.level2()
    metrics = view.metrics(5, 5)
    assert [(row.price, row.quantity) for row in metrics.bids] == [(D(99), D("0.3"))]
    assert [(row.price, row.quantity) for row in metrics.asks] == [(D(100), D(1))]

    view.load_snapshot([], [])
    assert engine.level2().metrics(5, 5) == metrics


def test_quantity_arithmetic_is_independent_of_callers_decimal_precision():
    engine = MatchingEngine()
    with localcontext() as context:
        context.prec = 6
        engine.submit("maker", "sell", "limit", D("999999999999.99999999"), D("101.12345678"))
        report = engine.submit("take", "buy", "market", D("0.00000001"))

    assert engine.get_order("maker").remaining_quantity == D("999999999999.99999998")
    assert report.summary.vwap == D("101.12345678")


def test_quantity_conservation_and_replay_after_every_submission():
    requests = (
        ("a", "buy", "limit", D("3.1"), D(99)),
        ("b", "buy", "limit", D("2.2"), D(99)),
        ("c", "sell", "limit", D(2), D(100)),
        ("d", "sell", "limit", D("4.4"), D(101)),
        ("e", "buy", "limit", D(3), D(100)),
        ("f", "sell", "market", D(5)),
        ("g", "buy", "market", D("7.3")),
        ("h", "sell", "market", D("7.9")),
    )

    def replay():
        engine = MatchingEngine()
        for request in requests:
            remaining_before = {order.order_id: order.remaining_quantity for order in engine.orders}
            report = engine.submit(*request)
            taker_remaining = report.order.original_quantity
            for fill in report.executions:
                assert 0 < fill.quantity <= remaining_before[fill.maker_order_id]
                assert fill.quantity <= taker_remaining
                remaining_before[fill.maker_order_id] -= fill.quantity
                taker_remaining -= fill.quantity

            assert taker_remaining == report.order.remaining_quantity + report.order.cancelled_quantity
            assert all(engine.get_order(order_id).remaining_quantity == quantity
                       for order_id, quantity in remaining_before.items())
            for order in engine.orders:
                quantities = order.filled_quantity, order.remaining_quantity, order.cancelled_quantity
                assert all(quantity >= 0 for quantity in quantities)
                assert sum(quantities) == order.original_quantity

            view = engine.level2().metrics(10, 10)
            if view.best_bid is not None and view.best_ask is not None:
                assert view.best_bid < view.best_ask
            if request[0] == "f":
                cancelled = engine.cancel("d")
                assert cancelled.remaining_quantity == 0
                assert cancelled.filled_quantity + cancelled.cancelled_quantity == cancelled.original_quantity

        assert sum(order.filled_quantity for order in engine.orders) == 2 * sum(
            trade.quantity for trade in engine.trades
        )
        return engine.orders, engine.trades, engine.level2().metrics(10, 10)

    assert replay() == replay()


def test_cli_demo_prints_label_and_execution_results(capsys):
    assert main(["--demo", "--symbol", "eth-usd"]) == 0
    output = capsys.readouterr().out
    assert "SIMULATED ETH-USD" in output
    assert "VWAP 101.25" in output
    assert "Adverse slippage 0.25" in output
    assert "Resting 1" in output
