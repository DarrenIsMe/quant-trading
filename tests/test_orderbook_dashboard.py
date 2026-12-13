from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from matplotlib.backend_bases import ResizeEvent
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.colors import to_rgba
from matplotlib.figure import Figure

from orderbook import dashboard as visual
from orderbook.book import OrderBook
from orderbook.dashboard import OrderBookDashboard
from orderbook.feed import DisplaySnapshot


@pytest.mark.parametrize("status", ["Stale", "Disconnected", "Synchronising"])
def test_dashboard_renders_and_hides_unavailable_prices(tmp_path, status):
    book = OrderBook()
    book.load_snapshot([(Decimal("48006.04"), Decimal("0.2"))],
                       [(Decimal("48006.05"), Decimal("0.4"))])
    figure = Figure(figsize=(10, 6))
    FigureCanvasAgg(figure)
    dashboard = OrderBookDashboard(figure, levels=3, imbalance_levels=2)

    dashboard.refresh(DisplaySnapshot("BTC-USD", "Live", metrics=book.metrics(3, 2)))
    values = [artist.get_text() for artist in figure.texts]
    assert "48,006.04" in values and "48,006.05" in values
    assert "0.01  /  0.0021 bp" in values
    assert "BTC-USD" in values
    assert dashboard._bids[0].get_visible() and dashboard._asks[0].get_visible()
    image = tmp_path / "orderbook.png"
    figure.savefig(image)
    assert image.read_bytes().startswith(b"\x89PNG\r\n\x1a\n")

    dashboard.refresh(DisplaySnapshot("BTC-USD", status, "Waiting for a new snapshot"))
    assert status.upper() in [artist.get_text() for artist in figure.texts]
    assert not dashboard._bids[0].get_visible() and not dashboard._asks[0].get_visible()
    assert not any(
        price in artist.get_text()
        for artist in figure.findobj(match=lambda artist: hasattr(artist, "get_text"))
        for price in ("48,006.04", "48,006.05")
    )
    assert all(len(line.get_xdata()) == 0 for line in figure.axes[-1].lines)


def test_telemetry_uses_connection_age_and_book_update_time():
    updated = datetime(2025, 1, 1, tzinfo=UTC)
    live = DisplaySnapshot("BTC-USD", "Live", last_update=updated, connected_at=100,
                           messages_received=60)

    assert visual._connection_text(live, 112, updated + timedelta(seconds=2.25)) == (
        "00:00:12", "5.0", "2.2s",
    )

    disconnected = replace(live, status="Disconnected", connected_at=None, messages_received=0)
    assert visual._connection_text(disconnected, 172, updated + timedelta(seconds=62)) == (
        "—", "—", "00:01:02",
    )
    reconnecting = replace(disconnected, status="Synchronising", connected_at=172)
    assert visual._connection_text(reconnecting, 172.5, updated - timedelta(seconds=2)) == (
        "00:00:00", "—", "0.0s",
    )


def test_timer_advances_age_without_a_new_book_view(monkeypatch):
    updated = datetime(2025, 1, 1, tzinfo=UTC)
    ticks = iter([110, 111])
    monkeypatch.setattr(visual, "monotonic", lambda: next(ticks))

    class Clock:
        times = iter([updated + timedelta(seconds=2), updated + timedelta(seconds=3)])

        @classmethod
        def now(cls, tz):
            return next(cls.times)

    monkeypatch.setattr(visual, "datetime", Clock)
    figure = Figure(figsize=(14, 8))
    FigureCanvasAgg(figure)
    panel = OrderBookDashboard(figure, levels=3, imbalance_levels=2)
    view = DisplaySnapshot("BTC-USD", "Live", last_update=updated, connected_at=100,
                           messages_received=22)

    panel.refresh(view)
    assert [text.get_text() for text in panel._health] == ["00:00:10", "2.2", "2.0s"]
    panel.refresh(view)
    assert [text.get_text() for text in panel._health] == ["00:00:11", "2.0", "3.0s"]


@pytest.mark.parametrize(
    "imbalance, x, color", [("0.5", .770, visual.BID), ("-0.5", .6725, visual.ASK), ("0", .770, visual.BID)]
)
def test_imbalance_bar_grows_from_neutral_in_correct_direction(imbalance, x, color):
    figure = Figure()
    FigureCanvasAgg(figure)
    panel = OrderBookDashboard(figure, levels=3, imbalance_levels=2)

    panel._update_imbalance(Decimal(imbalance))
    assert panel._imbalance_fill.get_x() == pytest.approx(x)
    assert panel._imbalance_fill.get_width() == pytest.approx(abs(float(imbalance)) * .195)
    assert panel._imbalance_fill.get_facecolor() == to_rgba(color)

    panel._update_imbalance(None)
    assert panel._imbalance_fill.get_width() == 0
    assert panel._imbalance_value.get_text() == "—"


def test_ladder_formats_visible_levels_and_scales_text_on_resize():
    book = OrderBook()
    book.load_snapshot(
        [(Decimal("1000.1"), Decimal("1.25")), (Decimal("999"), Decimal("0.00001234"))],
        [(Decimal("1000.125"), Decimal("0.1"))],
    )
    figure = Figure(figsize=(14, 8))
    canvas = FigureCanvasAgg(figure)
    panel = OrderBookDashboard(figure, levels=3, imbalance_levels=2)

    panel.refresh(DisplaySnapshot("BTC-USD", "Live", metrics=book.metrics(3, 2)))
    assert panel._bids[2][0].get_text() == "1,000.100"
    assert panel._bids[3][0].get_text() == "1.25000000"
    assert panel._bids[3][1].get_text() == "0.00001234"
    assert panel._asks[2][0].get_text() == "1,000.125"

    before = panel._title.get_fontsize()
    figure.set_size_inches(9, 5.5)
    event = ResizeEvent("resize_event", canvas)
    canvas.callbacks.process("resize_event", event)
    assert panel._title.get_fontsize() < before
    canvas.draw()
    renderer = canvas.get_renderer()
    for ladder in (panel._bids, panel._asks):
        price = ladder[2][0].get_window_extent(renderer)
        quantity = ladder[3][0].get_window_extent(renderer)
        assert price.x1 < quantity.x0
