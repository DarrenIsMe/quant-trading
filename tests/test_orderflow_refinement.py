from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace

from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.colors import to_rgba
from matplotlib.dates import date2num
from matplotlib.figure import Figure
import pytest

from market_data.models import Trade
from matching_engine.widgets import ASK, BID
from orderflow.analytics import Analytics
from orderflow.heatmap import heat_grid
from orderflow.models import BookSample, Event, ReceivedTrade, Settings
from orderflow.navigation import Navigation
from orderflow.performance import Performance, distribution
from orderflow.plots import HeatPlot, footprint_window, overview, profile
from orderflow.presentation import candle_at, cvd_points, ladder_rows, price_text, quantity_text
from orderflow.sampling import SampleSchedule

D = Decimal
BASE = datetime(2025, 1, 1, tzinfo=UTC)


def at(seconds):
    return BASE + timedelta(seconds=seconds)


def apply(state, seconds, kind, **payload):
    state.apply(Event(at(seconds), kind, payload))


def trade(state, identifier, seconds, price, quantity, side):
    item = ReceivedTrade(Trade(identifier, "BTC-USD", at(seconds), D(price), D(quantity), side), at(seconds))
    apply(state, seconds, "trade", **item.payload())


def chart(*args, **kwargs):
    fig = Figure(figsize=(8, 5), layout="constrained")
    return FigureCanvasAgg(fig), fig.subplots(*args, **kwargs)


def test_performance_uses_bounded_nearest_rank_distributions_and_rolling_rates():
    now = 0
    perf = Performance(capacity=4, rate_seconds=3, clock=lambda: now)
    assert distribution([]) is None
    for value in [100, 4, 1, 3, 2]:
        perf.observe("example", value)
    perf.count("matches", 4)
    now = 2_000_000_000
    perf.count("matches", 9)
    perf.duration("parse", now - 2_250_000)
    now = 3_000_000_000
    report = perf.summary()
    example = report["metrics"]["example"]
    assert (example.count, example.p50, example.p95, example.p99, example.maximum) == (4, 2, 4, 4, 4)
    assert report["metrics"]["parse"].p50 == 2.25
    assert report["rates"]["matches"] == 3
    assert report["counts"]["matches"] == 13


def test_display_timing_deduplicates_repaints_and_repeated_receipts():
    perf = Performance(clock=lambda: 0)
    perf.display(10_000_000, 5_000_000, 20_000_000)
    perf.display(10_000_000, 5_000_000, 22_000_000)
    perf.display(14_000_000, 5_000_000, 24_000_000)
    perf.display(11_000_000, 8_000_000, 25_000_000)
    report = perf.summary()
    assert report["counts"]["displayed snapshots"] == 2
    assert report["metrics"]["publication to display ms"].count == 2
    assert report["metrics"]["receipt to display ms"].p50 == 15
    assert report["metrics"]["receipt to display ms"].count == 1


def test_slot_uses_scheduled_time_after_delay_and_preserves_true_missing_and_stale():
    schedule = SampleSchedule(at(.6), 10., 1)
    assert schedule.take(10.39) is None
    first, skipped, delay = schedule.take(10.45)
    assert (first, skipped, delay) == (at(1), 0, pytest.approx(50))
    fourth, skipped, delay = schedule.take(13.45)
    assert (fourth, skipped, delay) == (at(4), 2, pytest.approx(50))
    fresh = BookSample(at(1.05), "live", ((D(100), D(2)),), ((D(102), D(3)),), slot_at=first)
    # UTC wall clock changed, but the recorded scheduled slot stays stable.
    stale = BookSample(at(3.99), "stale", slot_at=fourth)
    assert BookSample.from_payload(stale.at, stale.payload()) == stale
    grid = heat_grid((fresh, stale), Settings(bucket=D(1)))
    assert [col.state for col in grid.columns] == ["live", "missing", "missing", "stale"]
    assert grid.columns[-1].time == at(4)
    assert grid.columns[-1].observed_at == at(3.99)
    assert grid.columns[1].observed_at is None
    assert grid.columns[0].amounts[grid.prices.index(D(101))] == D(0)


def test_startup_status_renders_without_a_price_axis():
    state = Analytics(Settings())
    for seconds in (1, 3):
        apply(state, seconds, "book", **BookSample(at(seconds), "stale", slot_at=at(seconds)).payload())
    fig = Figure()
    canvas = FigureCanvasAgg(fig)
    heat = HeatPlot(fig)
    heat.draw(state.snapshot("LIVE"))
    canvas.draw()
    assert heat.masks.get_visible()
    assert not heat.scale.get_visible()
    assert [column.state for column in heat._grid.columns] == ["stale", "missing", "stale"]
    heat.hover(SimpleNamespace(inaxes=heat.axes, xdata=date2num(at(2.2)), ydata=.5))
    assert "missing" in heat._hover.get_text()


def test_ladder_brings_best_quotes_together_and_sums_each_side():
    sample = BookSample(at(1), "live", ((D("100.123"), D(".00000001")), (D("99"), D(3))),
                        ((D("101"), D(1)), (D("102"), D(2))))
    asks, bids = ladder_rows(sample, 2)
    assert asks == ((D(102), D(2), D(3)), (D(101), D(1), D(1)))
    assert bids[0] == (D("100.123"), D(".00000001"), D(".00000001"))
    assert bids[-1][-1] == D("3.00000001")
    assert ladder_rows(None, 2) == ((), ())
    assert price_text(D("100.123")) == "100.123"
    assert quantity_text(D(".00000001")) == "<0.000001"


def test_cvd_current_snapshot_marker_reconciles_after_pruning_reset_and_gap():
    state = Analytics(Settings(candles=2))
    apply(state, 0, "anchor", **{"from": at(0).isoformat()})
    for identifier, seconds in enumerate((1, 61, 121), 1):
        trade(state, identifier, seconds, "100", "2", "buy")
    active = state.snapshot("LIVE")
    points = cvd_points(active)
    assert len(active.candles) == 2
    assert points[0] == (at(120), D(4))
    assert points[-1] == (active.at, active.cvd) == (at(121), D(6))
    apply(state, 300, "coverage", status="verified", detail="test", through=at(300).isoformat())
    retired = state.snapshot("LIVE")
    assert retired.candles == ()
    assert cvd_points(retired) == ((at(300), D(6)),)
    apply(state, 310, "reset_cvd")
    reset = state.snapshot("LIVE")
    assert cvd_points(reset) == ((at(310), D(0)),)
    trade(state, 4, 311, "99", "1", "sell")
    active = state.snapshot("LIVE")
    assert cvd_points(active)[-1] == (active.at, D(-1))
    apply(state, 312, "gap", reason="Fixture", **{"from": at(312).isoformat()})
    gap = state.snapshot("LIVE")
    assert gap.cvd is None and not cvd_points(gap)


def test_rest_direction_no_signed_history_and_shared_cursor_inspection():
    state = Analytics(Settings())
    apply(state, 125, "anchor", **{"from": at(125).isoformat()})
    apply(state, 126, "history", candles=[
        [at(0).isoformat(), "100", "103", "99", "101", "10"],
        [at(60).isoformat(), "101", "104", "99", "100", "11"],
    ])
    trade(state, 1, 127, "103", "1", "sell")
    view = state.snapshot("LIVE")
    canvas, axes = chart(4, 1, sharex=True)
    overview(axes, view)
    navigation = Navigation(axes)
    navigation.update(view)
    canvas.draw()
    assert axes[0].patches[0].get_facecolor() == to_rgba(BID)
    assert axes[0].patches[1].get_facecolor() == to_rgba(ASK)
    assert len(axes[2].patches) == 1
    assert candle_at(view, at(59)) == view.candles[0]
    assert candle_at(view, at(60)) == view.candles[1]
    navigation.motion(SimpleNamespace(inaxes=axes[0], xdata=date2num(at(60)), ydata=100))
    assert all(line.get_visible() for line in navigation.crosshair)
    assert "Coinbase REST" in navigation.tooltip.get_text() and "Volume 11 BTC" in navigation.tooltip.get_text()
    original = axes[0].get_xlim()
    navigation.zoom(SimpleNamespace(inaxes=axes[0], xdata=date2num(at(60)), step=1))
    assert axes[0].get_xlim() != original
    assert all(axis.get_xlim() == axes[0].get_xlim() for axis in axes)
    navigation.reset()
    overview(axes, view)
    assert axes[0].get_xlim() == original
    overview(axes, Analytics(Settings(symbol="ETH-USD")).snapshot("LIVE"))
    assert all(axis.get_ylabel() == "ETH" for axis in axes[1:])
    assert navigation.crosshair[0] in axes[0].lines


def test_multi_footprint_and_profile_render_two_candles_without_mutating_snapshot():
    state = Analytics(Settings(bucket=D(1), profile_seconds=120))
    apply(state, 0, "anchor", **{"from": at(0).isoformat()})
    trade(state, 1, 10, "100", "1", "sell")
    trade(state, 2, 11, "102", "4", "buy")
    trade(state, 3, 70, "100", "2", "buy")
    view = state.snapshot("REPLAY")
    canvas, axes = chart(1, 2)
    footprint_window(axes[0], view.candles, view)
    profile(axes[1], view)
    canvas.draw()
    assert len(axes[0].get_xticklabels()) == 2
    assert "Δ 3" in axes[0].get_xticklabels()[0].get_text()
    assert "Δ 2" in axes[0].get_xticklabels()[1].get_text()
    assert "POC 102" in axes[1].legend_.get_texts()[0].get_text()
    assert state.snapshot("REPLAY") == view
    footprint_window(axes[0], (), replace(view, candles=()))
    canvas.draw()
