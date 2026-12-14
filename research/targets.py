"""Align future returns and purge labels that cross chronological boundaries."""

import numpy as np
import pandas as pd


def forward_targets(frame, horizons, *, seconds_per_step=None, tolerance_seconds=0):
    """First observed price at/after the requested time, within a bounded tolerance.

    For candle research, horizons are grid steps of seconds_per_step. For a
    sampled recording horizons are seconds and actual availability determines time.
    """
    if tolerance_seconds < 0 or seconds_per_step is not None and seconds_per_step < 1:
        raise ValueError("Invalid target cadence or tolerance")
    times = frame.index
    if not isinstance(times, pd.DatetimeIndex) or times.tz is None or not times.is_unique or not times.is_monotonic_increasing:
        raise ValueError("Decision times must be unique, ordered and timezone-aware")
    eligible = frame["eligible"].to_numpy(bool)
    segment = frame["segment"].to_numpy()
    price = frame["price"].to_numpy(float)
    rows = np.arange(len(frame))
    result = {}
    for horizon in horizons:
        if type(horizon) is not int or horizon < 1:
            raise ValueError("Horizons must be positive integers")
        nominal = times + pd.Timedelta(seconds=horizon * (seconds_per_step or 1))
        endpoint = times.searchsorted(nominal, side="left")
        base = rows[endpoint < len(times)]
        goal = endpoint[base]
        valid = (eligible[base] & eligible[goal] & (segment[base] == segment[goal])
                 & np.isfinite(price[base]) & np.isfinite(price[goal]) & (price[base] > 0) & (price[goal] > 0)
                 & ((times[goal] - nominal[base]) <= pd.Timedelta(seconds=tolerance_seconds)))
        base, goal = base[valid], goal[valid]
        target = pd.DataFrame(index=times)
        target["requested_at"] = nominal
        target["target_at"] = pd.Series(times[goal], index=times[base])
        simple = price[goal] / price[base] - 1
        target["forward_simple"] = pd.Series(simple, index=times[base])
        target["forward_log"] = pd.Series(np.log1p(simple), index=times[base])
        target["direction"] = pd.Series(np.sign(simple), index=times[base], dtype="Int8")
        result[horizon] = target
    return result


def chronological_splits(index, *, train_fraction=.60, validation_fraction=.20):
    """Ordered blocks chosen using feature timestamps alone."""
    if not 0 < train_fraction < 1 or not 0 < validation_fraction < 1 - train_fraction:
        raise ValueError("Train and validation fractions must leave a nonempty fraction for the test period")
    train_end = int(len(index) * train_fraction)
    validation_end = int(len(index) * (train_fraction + validation_fraction))
    return {
        "train": index[:train_end], "validation": index[train_end:validation_end],
        "test": index[validation_end:],
    }


def within_split(target, index):
    """Mask outcomes outside the split. The end time of every accepted label lies inside it."""
    target = target.loc[index].copy()
    if len(index):
        valid = target["target_at"].le(index[-1])
        note = target.columns.difference(["requested_at"])
        target[note] = target[note].where(valid, axis=0)
    return target


def walk_forward_splits(index, folds):
    """Expanding training, followed by distinct contiguous validation blocks."""
    if folds < 0:
        raise ValueError("Walk-forward folds cannot be negative")
    size = len(index) // (folds + 1)
    for i in range(1, folds + 1):
        if size:
            end = len(index) if i == folds else (i + 1) * size
            yield index[:i * size], index[i * size:end]
