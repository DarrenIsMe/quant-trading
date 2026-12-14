"""Build causal price, execution and sampled order-book features."""

import numpy as np
import pandas as pd

from market_data.models import interval_delta
from research.statistics import log_returns, rolling_mean, rolling_volatility, simple_returns, z_scores

FLOW_COLUMNS = ("buy_volume", "sell_volume", "delta", "normalized_delta", "trade_count",
                "trades_per_second", "average_trade_size", "buy_ratio", "vwap", "cvd_change")


def book_metrics(sample, depths=(1, 5, 10)):
    """Prices are in quote currency, sizes are in base units, and imbalance is unitless."""
    values = {key: np.nan for key in ("best_bid", "best_ask", "spread", "spread_bps", "mid", "microprice")}
    for depth in depths:
        values.update({f"depth_{depth}": np.nan, f"imbalance_{depth}": np.nan})
    if sample.status != "live":
        return values
    if sample.bids:
        values["best_bid"] = float(sample.bids[0][0])
    if sample.asks:
        values["best_ask"] = float(sample.asks[0][0])
    if sample.bids and sample.asks:
        bid, qb = sample.bids[0]
        ask, qa = sample.asks[0]
        mid = (bid + ask) / 2
        spread = ask - bid
        values.update(mid=float(mid), spread=float(spread), spread_bps=float(10_000 * spread / mid),
                      microprice=float((ask * qb + bid * qa) / (qb + qa)))
    for depth in depths:
        if sample.bid_truncated and len(sample.bids) < depth or sample.ask_truncated and len(sample.asks) < depth:
            continue
        buy = sum(quantity for _, quantity in sample.bids[:depth])
        sell = sum(quantity for _, quantity in sample.asks[:depth])
        values[f"depth_{depth}"] = float(buy + sell)
        if buy + sell:
            values[f"imbalance_{depth}"] = float((buy - sell) / (buy + sell))
    return values


def flow_metrics(buy, sell, count, notional, seconds):
    """Aggregate classified trades in a known interval. Ratios of zero activity are undefined."""
    total = buy + sell
    return {
        "buy_volume": buy, "sell_volume": sell, "delta": buy - sell, "trade_count": count,
        "trades_per_second": count / seconds, "normalized_delta": (buy - sell) / total if total else np.nan,
        "average_trade_size": total / count if count else np.nan,
        "buy_ratio": buy / total if total else np.nan, "vwap": notional / total if total else np.nan,
    }


def _with_price_features(frame, window, lag):
    groups = []
    for _, group in frame.groupby("segment", sort=False):
        group = group.copy()
        close = group["price"]
        group["return"] = simple_returns(close)
        group["log_return"] = log_returns(close)
        group["lagged_return"] = group["return"].shift(lag)
        group["momentum"] = simple_returns(close, window)
        group["ma_distance"] = close / rolling_mean(close, window) - 1
        group["volatility"] = rolling_volatility(group["return"], window)
        group["price_zscore"] = z_scores(close, window)
        group["volume_change"] = (group["volume"] / group["volume"].shift() - 1).replace(
            [np.inf, -np.inf], np.nan
        )
        groups.append(group)
    if not groups:
        return frame
    return pd.concat(groups)


def _candle_grid(dataset):
    rows = []
    previous, segment = None, 0
    step = interval_delta(dataset.metadata["interval"])
    for row in dataset.candles.itertuples(index=False):
        closed = row.coverage == "complete"
        missing = 0 if previous is None else max(0, (row.available_at - previous.available_at) // step - 1)
        if previous is not None and (previous.coverage != "complete" or not closed or missing):
            segment += 1
        rows.append({
            "decision_at": row.available_at, "slot_at": row.candle.open_time, "segment": segment,
            "observed": bool(row.candle.is_closed), "eligible": closed, "coverage": row.coverage,
            "trade_coverage": "uncertain", "missing_before": missing,
            "price": float(row.candle.close) if row.candle.is_closed else np.nan,
            "volume": float(row.candle.volume) if row.candle.is_closed else np.nan,
            "candle_range": float(row.candle.high - row.candle.low) if row.candle.is_closed else np.nan,
            "vwap": np.nan,
        })
        previous = row
    return pd.DataFrame(rows).set_index("decision_at")


def _book_grid(dataset, depths):
    if dataset.books.empty:
        raise ValueError("The recording contains no sampled books")
    step = pd.Timedelta(seconds=dataset.metadata["heat_seconds"])
    rows = []
    previous, segment = None, 0
    for book in dataset.books.itertuples(index=False):
        basis = book_metrics(book.sample, depths)
        eligible = np.isfinite(basis["mid"])
        if previous and (not previous["eligible"] or not eligible or book.slot_at - previous["slot_at"] != step
                         or book.interruption != previous["interruption"]
                         or book.capture_at <= previous["capture_at"]):
            segment += 1
        row = {
            **basis, "price": basis["mid"], "volume": np.nan, "decision_at": book.available_at,
            "capture_at": book.capture_at, "slot_at": book.slot_at, "sequence": book.sequence,
            "update_receipt_at": book.update_receipt_at, "explicit_slot": book.explicit_slot,
            "interruption": book.interruption, "segment": segment, "observed": book.sample.status == "live",
            "eligible": bool(eligible), "coverage": ("complete" if eligible else
                                                   "stale" if book.sample.status == "stale" else "one-sided"),
            "missing_before": book.missing_before,
        }
        rows.append(row)
        previous = row
    frame = pd.DataFrame(rows).drop_duplicates("decision_at", keep="last").set_index("decision_at")
    for depth in depths:
        key = f"depth_{depth}"
        frame[f"{key}_change"] = frame.groupby("segment")[key].diff()
    return frame


def _trade_coverage(dataset):
    rows = []
    status, since = "uncertain", None
    for event in dataset.events.itertuples(index=False):
        if event.kind == "coverage":
            next_status = "complete" if event.status == "verified" else event.status
        elif event.kind == "gap":
            next_status = "incomplete"
        elif event.kind == "anchor" or event.kind == "connection" and event.status != "Live":
            next_status = "uncertain"
        else:
            continue
        if next_status not in ("complete", "incomplete", "uncertain"):
            raise ValueError(f"Unknown trade coverage {next_status!r}")
        if next_status != status:
            since = event.available_at if next_status == "complete" else None
        status = next_status
        rows.append((event.sequence, status, since))
    return rows


def _add_book_flow(frame, dataset, seconds):
    trade = dataset.trades
    coverage = _trade_coverage(dataset)
    base_columns = pd.DataFrame(np.nan, index=frame.index, columns=list(FLOW_COLUMNS))
    base_columns["trade_coverage"] = "uncertain"
    if not coverage:
        return frame.join(base_columns)
    # This works within the local availability domain. Exchange times can lead the local clock.
    decisions = frame["sequence"].to_numpy()
    states = np.searchsorted([row[0] for row in coverage], decisions, side="right") - 1
    committed = np.searchsorted(trade["sequence"].to_numpy(dtype=int), decisions, side="right")
    starts = frame.index - pd.Timedelta(seconds=seconds)
    available = pd.DatetimeIndex(trade["available_at"], tz="UTC")
    beginnings = available.searchsorted(starts, side="right")
    buys = trade["quantity"].where(trade["side"].eq("buy"), 0).to_numpy(float)
    sells = trade["quantity"].where(trade["side"].eq("sell"), 0).to_numpy(float)
    buy_prefix = np.r_[0., buys.cumsum()]
    sell_prefix = np.r_[0., sells.cumsum()]
    notional = np.r_[0., (trade["price"] * trade["quantity"]).to_numpy(float).cumsum()]
    values = []
    for i, status_index in enumerate(states):
        _, status, since = coverage[status_index] if status_index >= 0 else (None, "uncertain", None)
        row = dict.fromkeys(FLOW_COLUMNS, np.nan)
        if status == "complete" and since <= starts[i] and frame["eligible"].iat[i]:
            left, right = beginnings[i], committed[i]
            row.update(flow_metrics(buy_prefix[right] - buy_prefix[left], sell_prefix[right] - sell_prefix[left],
                                    right - left, notional[right] - notional[left], seconds))
        elif status == "complete":
            status = "uncertain"
        if (i and status_index >= 0 and coverage[status_index][1] == "complete"
                and since <= frame.index[i - 1] and frame["eligible"].iat[i] and frame["eligible"].iat[i - 1]
                and frame["segment"].iat[i] == frame["segment"].iat[i - 1]):
            left, right = committed[i - 1], committed[i]
            row["cvd_change"] = (buy_prefix[right] - buy_prefix[left]) - (sell_prefix[right] - sell_prefix[left])
        row["trade_coverage"] = status
        values.append(row)
    return frame.join(pd.DataFrame(values, index=frame.index))


def _historical_trade_grid(dataset, seconds):
    trades = dataset.trades.copy()
    at = pd.DatetimeIndex(trades["event_at"], tz="UTC")
    slots = at.floor(f"{seconds}s")
    rows = []
    step = pd.Timedelta(seconds=seconds)
    prior, segment = None, 0
    for slot, group in trades.groupby(slots, sort=True):
        missing = 0 if prior is None else max(0, (slot - prior) // step - 1)
        segment += int(missing > 0)
        quantity = group["quantity"]
        flow = flow_metrics(quantity[group["side"].eq("buy")].sum(), quantity[group["side"].eq("sell")].sum(),
                            len(group), (group["price"] * quantity).sum(), seconds)
        rows.append({
            **flow, "decision_at": slot + step, "slot_at": slot, "eligible": False, "observed": True,
            "coverage": "uncertain", "trade_coverage": "uncertain", "segment": segment, "missing_before": missing,
            "price": group["price"].iloc[-1], "volume": quantity.sum(), "cvd_change": np.nan,
        })
        prior = slot
    return pd.DataFrame(rows).set_index("decision_at")


def build_features(dataset, *, window=20, lag=1, flow_seconds=5, depths=(1, 5, 10), sampling_seconds=None):
    """Create one grid without merging independent series or filling gaps."""
    kind = dataset.metadata["kind"]
    if window < 2 or min(lag, flow_seconds, *depths) < 1 or sampling_seconds is not None and sampling_seconds < 1:
        raise ValueError("Use a window of at least 2 and positive lag, depth and sampling parameters")
    if kind == "candles":
        if sampling_seconds is not None and sampling_seconds != interval_delta(dataset.metadata["interval"]).total_seconds():
            raise ValueError("Sampling seconds must equal the CSV candle cadence")
        frame = _candle_grid(dataset)
    elif kind == "recording":
        if sampling_seconds is not None and sampling_seconds != dataset.metadata["heat_seconds"]:
            raise ValueError("Sampling seconds must equal the recorded book sampling interval")
        frame = _add_book_flow(_book_grid(dataset, depths), dataset, flow_seconds)
        frame["volume"] = (frame["buy_volume"] + frame["sell_volume"]).where(frame["eligible"])
    else:
        frame = _historical_trade_grid(dataset, sampling_seconds or flow_seconds)
    frame["clock_basis"] = {"candles": "assumed_candle_close", "recording": "local_availability",
                            "trades": "exchange_time_only"}[kind]
    return _with_price_features(frame, window, lag)
