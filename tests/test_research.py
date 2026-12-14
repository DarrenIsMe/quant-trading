from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from market_data.models import Candle, Trade
from market_data.storage import write_candles, write_trades
from orderflow.__main__ import arguments as orderflow_arguments
from orderflow.models import BookSample, Event, ReceivedTrade, Settings
from orderflow.recording import Recorder
from research.data import liquidity_at, load_dataset
from research.features import book_metrics, build_features
from research.inference import holm, moving_block_correlation
from research.statistics import (
    arithmetic_mean, autocorrelation, covariance, cumulative_returns, downside_volatility, exponentially_weighted,
    geometric_mean, log_returns, pearson, quantiles, return_distribution, rolling_mean, rolling_volatility,
    simple_returns, spearman, standard_deviation, variance, z_scores,
)
from research.targets import chronological_splits, forward_targets, walk_forward_splits, within_split
from research.workflow import ResearchConfig, run_research

BASE = datetime(2025, 1, 1, tzinfo=UTC)
D = Decimal


def at(seconds):
    return BASE + timedelta(seconds=seconds)


def candle(index, price, *, symbol="BTC-USD", closed=True):
    p = D(str(price))
    return Candle(symbol, "1m", at(index * 60), p, p + 1, p - 1, p, D(index + 1), "coinbase", closed)


def capture(slot, *, live=True, explicit=True):
    return BookSample(at(slot + .2), "live" if live else "stale",
                      ((D(98), D(3)), (D(97), D(2))) if live else (),
                      ((D(102), D(1)), (D(103), D(4))) if live else (),
                      bid_truncated=live, ask_truncated=live,
                      update_at=at(slot + .1) if live else None, slot_at=at(slot) if explicit else None)


def recorded_fixture(path, late_release=2.3):
    recorder = Recorder(path, Settings(warmup=0))
    recorder.append(Event(at(0), "connection", {"status": "Live"}))
    recorder.append(Event(at(0), "coverage", {"status": "verified", "through": at(3).isoformat()}))

    def execution(identifier, announced, received, released, size, side):
        trade = Trade(identifier, "BTC-USD", at(announced), D("100"), D(size), side)
        recorder.append(Event(at(released), "trade", ReceivedTrade(trade, at(received)).payload()))

    execution(1, 4, 1, 1.1, "2", "buy")
    for slot in (1, 2, 3, 4, 6, 7, 8):
        sample = capture(slot, live=slot != 4, explicit=slot != 8)
        if slot == 7:
            recorder.append(Event(at(6.3), "connection", {"status": "Disconnected"}))
            recorder.append(Event(at(6.5), "connection", {"status": "Live"}))
        recorder.append(Event(sample.at, "book", sample.payload()))
        if slot == 2:
            execution(2, 7, 1.5, late_release, "1", "sell")
    recorder.close()
    return load_dataset(path, kind="recording")


def test_financial_formulas_and_no_filling():
    returns = simple_returns([100, 110, 99, np.nan, 120, 0, 130])
    assert returns.iloc[1:3].tolist() == pytest.approx([.1, -.1])
    assert returns.iloc[3:].isna().all()
    assert log_returns([100, 110, 99]).iloc[1:].tolist() == pytest.approx(np.log([1.1, .9]))
    assert cumulative_returns([.1, -.1]).iloc[-1] == pytest.approx(-.01)
    assert pd.isna(cumulative_returns([.1, np.nan, .5]).iloc[-1])
    assert pd.isna(cumulative_returns([.1, -1.1]).iloc[-1])
    with pytest.raises(ValueError, match="Lag periods"):
        simple_returns([100, 110], periods=-1)
    assert arithmetic_mean([1, np.nan, 2, 3]) == 2
    assert geometric_mean([.1, -.1]) == pytest.approx(np.sqrt(.99) - 1)
    assert variance([1, 2, 3]) == 1
    assert standard_deviation([1, 2, 3], ddof=0) == pytest.approx(np.sqrt(2 / 3))
    assert return_distribution([1, None, -1])["n"] == 2


def test_rolling_weighted_statistics_and_rank_correlation():
    assert rolling_mean([1, 2, None, 4, 5], 2).iloc[1] == 1.5
    assert rolling_mean([1, 2, None, 4, 5], 2).iloc[2:4].isna().all()
    assert rolling_volatility([1, 2, 3], 3).iloc[-1] == 1
    assert z_scores([1, 2, 3], 3).iloc[-1] == 1
    assert z_scores([2, 2, 2], 2).isna().all()
    assert exponentially_weighted([2, 4, None], 2)["mean"].iloc[1] == pytest.approx(10 / 3)
    assert exponentially_weighted([2, 4, None], 2)["mean"].iloc[2:].isna().all()
    assert quantiles([1, 2, 3], [.5]).iloc[0] == 2
    assert covariance([1, 2, 3], [2, 4, 6]) == 2
    assert pearson([1, 2, None, 3], [2, 4, 0, 6]) == pytest.approx(1)
    assert spearman([1, 1, 3], [3, 3, 1]) == pytest.approx(-1)
    assert autocorrelation([1, 2, 3, 4], [1]).loc[1] == pytest.approx(1)
    assert downside_volatility([-.2, .5, -.1]) == pytest.approx(np.sqrt(.05 / 3))


def test_loaders_enforce_identity_duplicates_and_unavailable_receipts(tmp_path):
    path = tmp_path / "candles.csv"
    write_candles(path, [candle(2, 101), candle(0, 100)])
    dataset = load_dataset(path, kind="candles", product="btc-usd")
    frame = build_features(dataset, window=2)
    assert list(frame.index) == [at(60), at(180)]
    assert frame["missing_before"].tolist() == [0, 1]
    with pytest.raises(ValueError, match="Requested product"):
        load_dataset(path, kind="candles", product="ETH-USD")
    write_candles(path, [candle(0, 100), candle(0, 100)])
    with pytest.raises(ValueError, match="Duplicate candle"):
        load_dataset(path, kind="candles")
    write_candles(path, [candle(0, 100), candle(1, 100, symbol="ETH-USD")])
    with pytest.raises(ValueError, match="one product"):
        load_dataset(path, kind="candles")
    ticks = tmp_path / "trades.csv"
    one = Trade(1, "BTC-USD", at(1), D(99), D(2), "buy")
    two = Trade(2, "BTC-USD", at(2), D(102), D(1), "sell")
    write_trades(ticks, [two, one])
    source = load_dataset(ticks, kind="trades")
    assert source.trades["receipt_at"].isna().all()
    rows = build_features(source, window=2)
    assert not rows["eligible"].any()
    assert rows["vwap"].iloc[0] == 100
    assert rows["normalized_delta"].iloc[0] == pytest.approx(1 / 3)
    assert forward_targets(rows, [1])[1]["target_at"].isna().all()


def test_candle_features_keep_targets_separate_and_refuse_to_bridge_gaps(tmp_path):
    path = tmp_path / "candles.csv"
    prices = [candle(0, 100), candle(1, 110), candle(2, 121), candle(4, 100),
              candle(5, 110), candle(6, 120, closed=False)]
    write_candles(path, prices)
    frame = build_features(load_dataset(path, kind="candles"), window=2)
    assert frame.loc[at(180), "momentum"] == pytest.approx(.21)
    assert frame.loc[at(180), "ma_distance"] == pytest.approx(121 / 115.5 - 1)
    assert pd.isna(frame.loc[at(300), "return"])
    assert frame["vwap"].isna().all()
    targets = forward_targets(frame, [1, 2], seconds_per_step=60)
    assert targets[1].loc[at(60), "forward_simple"] == pytest.approx(.1)
    assert targets[2].loc[at(60), "forward_log"] == pytest.approx(np.log(1.21))
    assert targets[1].loc[at(60), "direction"] == 1
    assert pd.isna(targets[1].loc[at(180), "forward_simple"])
    assert pd.isna(targets[1].loc[at(360), "forward_simple"])
    assert "forward_simple" not in frame
    write_candles(path, [*prices[:3], candle(4, 10000), *prices[4:]])
    changed = build_features(load_dataset(path, kind="candles"), window=2)
    pd.testing.assert_frame_equal(frame.loc[:at(180)], changed.loc[:at(180)])


def test_recording_time_domains_coverage_gaps_and_no_late_trade_leakage(tmp_path):
    dataset = recorded_fixture(tmp_path / "capture")
    assert dataset.trades.loc[1, "event_at"] == at(7)
    assert dataset.trades.loc[1, "receipt_at"] == at(1.5)
    assert dataset.trades.loc[1, "available_at"] == at(2.3)
    assert dataset.books.loc[0, "capture_at"] == at(1.2)
    assert dataset.books.loc[0, "slot_at"] == at(1)
    assert dataset.books.loc[0, "update_receipt_at"] == at(1.1)
    assert dataset.metadata["clock_audit"]["negative_clock_differences"] == 2
    assert not dataset.books.loc[6, "explicit_slot"]
    assert dataset.books.loc[4, "missing_before"] == 1
    assert dataset.events.iloc[1]["exchange_through"] == at(3)

    frame = build_features(dataset, window=2, flow_seconds=2, depths=(1, 3))
    assert frame.loc[at(2.2), "buy_volume"] == 2
    assert frame.loc[at(2.2), "sell_volume"] == 0
    assert frame.loc[at(3.2), "delta"] == -1
    assert frame.loc[at(3.2), "cvd_change"] == -1
    assert frame.loc[at(3.2), "trade_coverage"] == "complete"
    assert pd.isna(frame.loc[at(3.2), "imbalance_3"])
    targets = forward_targets(frame, [1], tolerance_seconds=.1)[1]
    assert targets.loc[at(1.2), "forward_simple"] == 0
    assert pd.isna(targets.loc[at(3.2), "target_at"])
    assert pd.isna(targets.loc[at(6.2), "target_at"])


def test_same_wall_time_does_not_admit_a_trade_recorded_after_the_decision(tmp_path):
    data = recorded_fixture(tmp_path / "same-time", late_release=2.2)
    frame = build_features(data, window=2, flow_seconds=2)
    assert frame.loc[at(2.2), "sell_volume"] == 0
    assert frame.loc[at(3.2), "sell_volume"] == 1


def test_collect_arguments_require_a_new_recording_name_and_bound_size():
    config = orderflow_arguments(["--collect", "15", "--record", "research-capture", "--record-max-mib", "30"])
    assert config.collect == 15 and config.record_max_mib == 30
    with pytest.raises(SystemExit):
        orderflow_arguments(["--collect", "15"])
    with pytest.raises(SystemExit):
        orderflow_arguments(["--collect", "15", "--record", "research-capture", "--record-max-mib", "0"])


def test_book_calculations_and_zero_unobserved_stale_missing():
    sample = capture(1)
    metrics = book_metrics(sample)
    assert metrics["mid"] == 100
    assert metrics["spread"] == 4
    assert metrics["spread_bps"] == 400
    assert metrics["microprice"] == 101
    assert metrics["imbalance_1"] == .5
    assert metrics["depth_1"] == 4
    assert liquidity_at(sample, D(98), D(1)) == ("observed", D(3))
    assert liquidity_at(sample, D(100), D(1)) == ("zero", D(0))
    assert liquidity_at(sample, D(104), D(1)) == ("unobserved", None)
    assert liquidity_at(capture(2, live=False), D(100), D(1)) == ("stale", None)
    assert liquidity_at(None, D(100), D(1)) == ("missing", None)
    assert liquidity_at(capture(2, live=False), D(0), D(1)) == ("stale", None)


def test_forward_tolerance_and_purged_chronological_boundaries():
    times = pd.DatetimeIndex([at(s) for s in (.0, 1.1, 2.7, 3.8, 4.9, 6, 7, 8, 9, 10)])
    frame = pd.DataFrame({"price": np.arange(10) + 10, "eligible": True, "segment": 0}, index=times)
    target = forward_targets(frame, [1], tolerance_seconds=.2)[1]
    assert target.loc[times[0], "target_at"] == times[1]
    assert target.loc[times[0], "forward_simple"] == pytest.approx(.1)
    assert pd.isna(target.loc[times[1], "target_at"])
    splits = chronological_splits(times, train_fraction=.4, validation_fraction=.3)
    assert splits["train"][-1] < splits["validation"][0] < splits["test"][0]
    assert target.loc[times[3], "target_at"] == times[4]
    assert pd.isna(within_split(target, splits["train"]).loc[times[3], "target_at"])
    folds = list(walk_forward_splits(times, 2))
    assert len(folds) == 2 and all(early[-1] < later[0] for early, later in folds)


def test_block_bootstrap_is_seeded_and_does_not_bridge_short_segments():
    x = np.arange(100, dtype=float)
    y = np.sin(x) + x
    options = {"block": 5, "repeats": 99, "seed": 2, "minimum": 30}
    fit = moving_block_correlation(x, y, np.arange(100), np.zeros(100), **options)
    assert fit == moving_block_correlation(x, y, np.arange(100), np.zeros(100), **options)
    assert fit["ci95"][0] > .9
    assert moving_block_correlation(x, y, np.arange(100), np.arange(100) // 2, **options) is None
    assert holm({"one": .01, "two": .02, "three": .9}) == {"one": .03, "two": .04, "three": .9}


def test_research_report_is_reproducible(tmp_path):
    path = tmp_path / "daily.csv"
    write_candles(path, [candle(i, 100 + (i * 7) % 19 + i / 10) for i in range(90)])
    config = ResearchConfig(str(path), "candles", horizons=(1, 2), bootstrap=99, block=3, minimum=10,
                            window=5, experiments=("A", "B"), walk_folds=1)
    outputs = (tmp_path / "run1", tmp_path / "run2")
    a, b = (run_research(config, output) for output in outputs)
    assert a == b
    assert a["rows"] == 90
    assert a["experiments"][0]["phases"]["train"]["inference"]["n"] > 10
    assert a["experiments"][0]["walk_forward"]
    for name in ("config.json", "results.json", "features.csv", "targets-1.csv", *a["charts"]):
        first, second = (Path(output, name).read_bytes() for output in outputs)
        assert first == second
