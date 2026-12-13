from decimal import Decimal
from types import SimpleNamespace

import pytest
from matplotlib.backends.backend_agg import FigureCanvasAgg

from matching_engine import MatchingEngine
from matching_engine.book_views import read_book_views
from matching_engine.dashboard import MatchingDashboard
from matching_engine.demo import seeded_engine
from matching_engine.depth_chart import DepthChart

D = Decimal


def levels(rows):
    return [(row.price, row.quantity, row.order_count, row.cumulative) for row in rows]


def test_price_levels_aggregate_same_price_orders_and_walk_outward():
    book = read_book_views(seeded_engine())

    assert levels(book.bids) == [(99, 5, 2, 5), (98, 4, 1, 9)]
    assert levels(book.asks) == [(101, 3, 2, 3), (102, 4, 1, 7)]
    assert [(row.order.order_id, row.position) for row in book.buy_orders] == [
        ("BID-A", 1), ("BID-B", 2), ("BID-C", 1),
    ]
    assert book.metrics.best_bid == 99
    assert book.metrics.best_ask == 101
    assert book.metrics.mid_price == 100


def test_add_fill_cancel_and_reset_change_quantities_counts_and_depth():
    engine = seeded_engine()
    engine.submit("EXTRA", "sell", "limit", D(2), D(101))
    assert levels(read_book_views(engine).asks) == [(101, 5, 3, 5), (102, 4, 1, 9)]

    engine.submit("PARTIAL", "buy", "market", D("0.5"))
    assert levels(read_book_views(engine).asks) == [(101, D("4.5"), 3, D("4.5")), (102, 4, 1, D("8.5"))]

    engine.submit("TAKE-HEAD", "buy", "market", D("0.5"))
    assert levels(read_book_views(engine).asks) == [(101, 4, 2, 4), (102, 4, 1, 8)]

    engine.cancel("EXTRA")
    assert levels(read_book_views(engine).asks) == [(101, 2, 1, 2), (102, 4, 1, 6)]
    engine.cancel("ASK-B")
    after_cancel = read_book_views(engine)
    assert levels(after_cancel.asks) == [(102, 4, 1, 4)]
    assert after_cancel.metrics.best_ask == 102

    reset = read_book_views(MatchingEngine(engine.symbol))
    assert reset.bids == reset.asks == reset.buy_orders == reset.sell_orders == ()


def test_reading_either_view_preserves_queues_orders_and_executions():
    engine = seeded_engine()
    engine.submit("BUY", "buy", "market", D("0.5"))
    before = engine.orders, engine.trades, engine.resting_orders("buy"), engine.resting_orders("sell")

    for _ in range(2):
        snapshot = read_book_views(engine)
        assert snapshot.sell_orders[0].order.order_id == "ASK-A"
        assert snapshot.asks[0].order_count == 2
        assert snapshot.metrics.ask_liquidity == D("6.5")

    after = engine.orders, engine.trades, engine.resting_orders("buy"), engine.resting_orders("sell")
    assert after == before


@pytest.mark.parametrize("side", ["buy", "sell"])
def test_one_sided_and_empty_books_show_only_available_quotes_on_chart(side):
    engine = MatchingEngine("ETH-USD")
    engine.submit("ONLY", side, "limit", D("2.5"), D(100))
    chart = DepthChart(engine.symbol)
    FigureCanvasAgg(chart.figure)

    view = read_book_views(engine)
    chart.update(view.metrics)
    assert chart.best_bid.get_visible() is (side == "buy")
    assert chart.best_ask.get_visible() is (side == "sell")
    assert not chart.mid_price.get_visible()
    assert not chart.empty.get_visible()
    assert list(chart.bid_line.get_ydata() if side == "buy" else chart.ask_line.get_ydata()) == [2.5]
    assert chart.axes.get_xlabel() == "Price (USD)"
    assert chart.axes.get_ylabel().replace("\n", " ") == "Cumulative quantity (ETH)"

    engine.cancel("ONLY")
    chart.update(read_book_views(engine).metrics)
    assert chart.empty.get_visible()
    assert not any(line.get_visible() for line in (chart.best_bid, chart.best_ask, chart.mid_price))
    assert len(chart.bid_line.get_xdata()) == len(chart.ask_line.get_xdata()) == 0
    chart.figure.canvas.draw()


@pytest.mark.parametrize("size", [(7.1, 1.55), (10.3, 2.55)])
def test_depth_chart_renders_two_sides_in_compact_and_full_plot_areas(size):
    chart = DepthChart("BTC-USD")
    canvas = FigureCanvasAgg(chart.figure)
    chart.figure.set_size_inches(*size)
    chart.update(read_book_views(seeded_engine()).metrics)

    assert list(chart.bid_line.get_xdata()) == [0.0, -1.0]
    assert list(chart.ask_line.get_xdata()) == [2.0, 3.0]
    assert list(chart.bid_line.get_ydata()) == [5.0, 9.0]
    assert list(chart.ask_line.get_ydata()) == [3.0, 7.0]
    assert all(line.get_visible() for line in (chart.best_bid, chart.best_ask, chart.mid_price))
    assert list(chart.mid_price.get_xdata()) == [1.0, 1.0]
    assert chart.axes.xaxis.get_major_formatter()(0) == "99"

    canvas.draw()
    figure_box = chart.figure.bbox
    left, right = chart.axes.get_xlim()
    visible_ticks = [
        label for value, label in zip(chart.axes.get_xticks(), chart.axes.get_xticklabels(), strict=True)
        if left <= value <= right
    ]
    labels = (chart.axes.xaxis.label, chart.axes.yaxis.label, *visible_ticks)
    for label in labels:
        bounds = label.get_window_extent(canvas.get_renderer())
        assert 0 <= bounds.x0 <= bounds.x1 <= figure_box.width
        assert 0 <= bounds.y0 <= bounds.y1 <= figure_box.height


def test_hover_zoom_and_reset_use_current_prices_on_headless_canvas():
    engine = seeded_engine()
    chart = DepthChart(engine.symbol)
    FigureCanvasAgg(chart.figure)
    chart.update(read_book_views(engine).metrics)
    original = chart.axes.get_xlim()

    pointer = SimpleNamespace(inaxes=chart.axes, xdata=2.0, step=1)
    chart._hover_at(pointer)
    assert chart.hover.get_visible()
    assert chart.hover.get_text() == "Ask 101 USD  •  Cumulative 3 BTC"

    chart._zoom_at(pointer)
    assert chart.axes.get_xlim()[0] > original[0]
    assert chart.axes.get_xlim()[1] < original[1]
    chart.reset_zoom()
    assert chart.axes.get_xlim() == original

    engine.cancel("ASK-A")
    chart.update(read_book_views(engine).metrics)
    assert not chart.hover.get_visible()
    chart._hover_at(pointer)
    assert chart.hover.get_text().endswith("Cumulative 2 BTC")


def test_close_prices_stay_distinct_when_plotted_at_large_nominal_prices():
    engine = MatchingEngine()
    bid = D("999999999999.00000001")
    ask = D("999999999999.00000002")
    engine.submit("BID", "buy", "limit", D(1), bid)
    engine.submit("ASK", "sell", "limit", D(1), ask)
    chart = DepthChart(engine.symbol)
    FigureCanvasAgg(chart.figure)
    chart.update(read_book_views(engine).metrics)

    assert chart.best_bid.get_xdata()[0] == 0
    assert chart.best_ask.get_xdata()[0] == 1e-8
    assert chart.axes.xaxis.get_major_formatter()(1e-8) == str(ask)


def test_dashboard_refresh_updates_both_tables_and_chart_without_a_tk_window():
    class RecordingTable:
        def replace(self, rows, **_):
            self.rows = tuple(rows)

    panel = MatchingDashboard.__new__(MatchingDashboard)
    panel.engine = seeded_engine()
    panel.market_cards = [SimpleNamespace(configure=lambda **_: None) for _ in range(5)]
    panel.ladders = {side: RecordingTable() for side in ("buy", "sell")}
    panel.price_levels = {side: RecordingTable() for side in ("buy", "sell")}
    panel.depth_chart = DepthChart(panel.engine.symbol)
    FigureCanvasAgg(panel.depth_chart.figure)
    panel.affected = set()
    panel.inspected_id = None
    panel._render_orders = lambda: None
    panel._inspect = lambda: None

    panel._refresh()
    assert panel.ladders["sell"].rows[0].values[0] == "Sample sell 2"
    assert panel.price_levels["sell"].rows[0].values == ("101", "3", 2, "3")
    assert panel.depth_chart.ask_line.get_ydata()[0] == 3

    panel.engine.submit("BUY", "buy", "market", D(1))
    panel.engine.cancel("ASK-HIGH")
    panel._refresh()
    assert [row.key for row in panel.ladders["sell"].rows] == ["ASK-B"]
    assert [row.values for row in panel.price_levels["sell"].rows] == [("101", "2", 1, "2")]
    assert list(panel.depth_chart.ask_line.get_ydata()) == [2]

    panel.engine = MatchingEngine()
    panel._refresh()
    assert not panel.ladders["sell"].rows and not panel.price_levels["sell"].rows
    assert panel.depth_chart.empty.get_visible()
