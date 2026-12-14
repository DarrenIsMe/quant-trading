from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.figure import Figure

from market_data.models import Trade
from orderflow import analytics, plots
from orderflow.analytics import Analytics
from orderflow.heatmap import heat_grid
from orderflow.models import BookSample, Event, ReceivedTrade, Settings, ZERO, price_bucket

D = Decimal
BASE = datetime(2025, 1, 1, tzinfo=UTC)


def at(seconds):
    return BASE + timedelta(seconds=seconds)


def trade_event(identifier, seconds, price, size, side, *, arrived=None):
    receipt = at(seconds if arrived is None else arrived)
    trade = Trade(identifier, "BTC-USD", at(seconds), D(price), D(size), side)
    return Event(receipt, "trade", ReceivedTrade(trade, receipt).payload())


def event(state, seconds, kind, **data):
    state.apply(Event(at(seconds), kind, data))


def start(**options):
    state = Analytics(Settings(**options))
    event(state, 0, "anchor", **{"from": BASE.isoformat()})
    return state


def test_event_time_ohlcv_and_late_trades_across_boundary():
    state = start()
    for row in (
        trade_event(1, 59, "102", "2", "buy"),
        trade_event(2, 20, "100", "1", "sell", arrived=60),
        trade_event(3, 59, "101", "3", "buy", arrived=60),
        trade_event(4, 60, "103", "4", "sell"),
        trade_event(5, 45, "99", "1", "sell", arrived=61),
    ):
        state.apply(row)
    first, second = state.candles()
    assert first.candle.open == 100 and first.candle.close == 101
    assert (first.candle.high, first.candle.low, first.candle.volume) == (102, 99, 7)
    assert first.candle.is_closed and not second.candle.is_closed
    assert second.candle.open_time == at(60)
    assert second.volume.delta == -4
    assert state.last_trade.trade.trade_id == 4


def test_delta_cvd_footprint_profile_and_tape_filter_reconcile():
    state = start(bucket=D("1"))
    for row in (
        trade_event(1, 10, "101.6", "2", "buy"),
        trade_event(2, 11, "101.9", "1", "sell"),
        trade_event(3, 12, "100.2", "3", "sell"),
    ):
        state.apply(row)
    view = state.snapshot("LIVE")
    bar, = view.candles
    assert bar.volume.total == bar.volume.buy + bar.volume.sell == bar.candle.volume == 6
    assert bar.volume.delta == bar.volume.buy - bar.volume.sell == -2
    assert sum(level.total for _, level in bar.footprint) == bar.volume.total
    assert sum(level.delta for _, level in bar.footprint) == bar.volume.delta
    assert dict(bar.footprint)[D(101)].imbalance == D(1) / 3
    assert view.profile.volume == 6
    assert view.profile.poc == 100  # Equal volume at 100 and 101 selects the lower bucket.
    assert view.cvd == -2
    assert [item.trade.trade_id for item in view.time_and_sales(D(3))] == [3]
    assert view.cvd == state.snapshot("LIVE").cvd and view.profile.volume == state.profile().volume
    assert price_bucket(D("101.99"), D(".5")) == D("101.5")


def test_profile_uses_event_time_when_exchange_clock_is_ahead():
    state = start()
    state.apply(trade_event(1, 11, "100", "2", "buy", arrived=10))
    assert state.profile().volume == state.cvd_total == 2


def test_cvd_reset_preserves_candles_tape_and_excludes_previous_session_delta():
    state = start()
    state.apply(trade_event(1, 1, "100", "2", "sell"))
    event(state, 2, "reset_cvd")
    state.apply(trade_event(2, 3, "100", "5", "buy"))
    view = state.snapshot("LIVE")
    bar, = view.candles
    assert len(view.tape) == 2 and bar.volume.total == 7
    assert view.cvd_started == at(2)
    assert bar.volume.delta == 3 and view.cvd == bar.cvd == 5


def test_coverage_marks_initial_boundary_unverified_tail_and_unrecoverable_gap():
    state = Analytics(Settings())
    event(state, 12, "anchor", **{"from": at(12).isoformat()})
    state.apply(trade_event(1, 14, "100", "1", "buy"))
    state.apply(trade_event(2, 61, "100", "2", "buy"))
    event(state, 120, "coverage", status="verified", detail="heartbeat", through=at(120).isoformat())
    assert [row.coverage for row in state.candles()] == ["incomplete", "verified"]

    event(state, 143, "gap", reason="REST could not recover", **{"from": at(121).isoformat()})
    state.apply(trade_event(5, 144, "101", "1", "sell"))
    state.apply(trade_event(5, 144, "101", "1", "sell", arrived=145))
    row = state.candles()[-1]
    assert row.coverage == "incomplete" and row.candle.volume == 1
    assert state.snapshot("LIVE").cvd is None and state.gap_count == 1


def test_warmup_stays_separate_from_local_candle_and_signed_metrics():
    state = Analytics(Settings())
    event(state, 65, "anchor", **{"from": at(65).isoformat()})
    event(state, 66, "history", candles=[
        [at(0).isoformat(), "98", "103", "96", "99", "900"],
        [at(60).isoformat(), "100", "103", "96", "101", "800"],
    ])
    state.apply(trade_event(6, 67, "100", "2", "buy"))
    historical, local = state.candles()
    assert historical.coverage == "exchange history" and historical.volume is None
    assert historical.candle.volume == 900 and local.candle.volume == 2
    assert state.profile().volume == 2 and state.cvd_total == 2


def test_bounded_tape_candles_profile_footprint_and_observations(monkeypatch):
    state = start(candles=2, tape=2, heat_samples=2)
    monkeypatch.setattr(analytics, "PROFILE_CAPACITY", 2)
    monkeypatch.setattr(analytics, "MAX_PRICE_BUCKETS", 1)
    for identifier, seconds, price in ((1, 1, 100), (2, 61, 100), (3, 121, 100), (4, 122, 110)):
        state.apply(trade_event(identifier, seconds, str(price), "1", "buy"))
        sample = BookSample(at(seconds), "stale")
        state.apply(Event(sample.at, "book", sample.payload()))
    view = state.snapshot("LIVE")
    assert len(view.tape) == len(view.books) == len(view.candles) == 2
    assert view.cvd == view.candles[-1].cvd == 4
    assert view.candles[-1].footprint is None and view.candles[-1].volume.total == 2
    assert view.profile.coverage == "incomplete · retention limit"


def test_heatmap_distinguishes_unobserved_zero_missing_and_stale():
    settings = Settings(bucket=D("1"), heat_samples=5, heat_range=9)
    fresh = BookSample(at(1), "live", ((D(100), D(2)), (D(99), D(3))), ((D(102), D(4)),),
                       True, False, at(1), D("100"))
    stale = BookSample(at(3), "stale")
    grid = heat_grid((fresh, stale), settings)
    assert [col.state for col in grid.columns] == ["live", "missing", "stale"]
    values = dict(zip(grid.prices, grid.columns[0].amounts, strict=True))
    assert values[D(99)] is None
    assert values[D(100)] == 2 and values[D(101)] == ZERO and values[D(102)] == 4
    assert grid.columns[0].last_price == 100
    assert all(value is None for value in grid.columns[1].amounts)


def test_headless_chart_renderers_and_empty_states():
    state = start(bucket=D(1))
    state.apply(trade_event(1, 1, "100", "2", "buy"))
    state.apply(trade_event(2, 61, "102", "1", "sell"))
    event(state, 61, "connection", status="Live")
    sample = BookSample(at(61), "live", ((D(99), D(3)),), ((D(102), D(5)),),
                        update_at=at(61), last_price=D(102))
    state.apply(Event(sample.at, "book", sample.payload()))
    view = state.snapshot("LIVE")
    figure = Figure(figsize=(8, 6), layout="constrained")
    canvas = FigureCanvasAgg(figure)
    charts = figure.subplots(4, 1, sharex=True)
    plots.overview(charts, view)
    canvas.draw()
    assert len(charts[1].patches) > 0 and charts[3].lines
    plots.overview(charts, Analytics(Settings()).snapshot("LIVE"))
    canvas.draw()

    other = Figure(figsize=(9, 4))
    canvas = FigureCanvasAgg(other)
    axes = other.subplots(1, 3)
    plots.footprint(axes[0], view.candles[-1], view)
    plots.profile(axes[1], view)
    plots.depth(axes[2], view)
    canvas.draw()
    assert axes[0].patches and axes[1].patches and axes[2].lines

    heat_figure = Figure(figsize=(7, 3))
    canvas = FigureCanvasAgg(heat_figure)
    heat = plots.HeatPlot(heat_figure)
    heat.draw(view)
    canvas.draw()
    assert heat.scale.get_visible() and heat.axes.collections
