"""Time-series-aware association estimates and multiplicity adjustment."""

import math

import numpy as np


def paired_association(x, y):
    """Pearson correlation, conditional on a nonconstant complete pair sample."""
    dx, dy = x - x.mean(), y - y.mean()
    denominator = np.linalg.norm(dx) * np.linalg.norm(dy)
    return float(dx @ dy / denominator) if denominator else None


def moving_block_correlation(x, y, positions, segments, *, block, repeats, seed, minimum):
    """Bootstrap paired correlation using only complete contiguous blocks.

    Repeated blocks preserve within-block dependence. The centred two-sided
    bootstrap p-value is approximate and assumes a stable dependence structure.
    """
    if len(x) < max(minimum, block * 5):
        return None
    same_run = (np.diff(positions) == 1) & (np.diff(segments) == 0)
    breaks = np.flatnonzero(~same_run) + 1
    runs = np.split(np.arange(len(x)), breaks)
    starts = []
    eligible = []
    for run in runs:
        if len(run) >= block:
            starts.extend(run[:len(run) - block + 1])
            eligible.extend(run)
    if len(eligible) < max(minimum, block * 5):
        return None
    observed = paired_association(x[eligible], y[eligible])
    if observed is None:
        return None
    rng = np.random.default_rng(seed)
    block_count = math.ceil(len(eligible) / block)
    offsets = np.arange(block)
    estimates = []
    for _ in range(repeats):
        draw = (rng.choice(starts, size=block_count)[:, None] + offsets).ravel()[:len(eligible)]
        value = paired_association(x[draw], y[draw])
        if value is not None:
            estimates.append(value)
    if len(estimates) < repeats * .9:
        return None
    interval = np.quantile(estimates, [.025, .975])
    deviations = np.abs(np.asarray(estimates) - observed)
    return {
        "method": "paired moving-block bootstrap", "effect": "Pearson r", "n": len(eligible),
        "block": block, "repeats": len(estimates), "r": observed, "ci95": interval.tolist(),
        "p_value": float((1 + np.count_nonzero(deviations >= abs(observed))) / (1 + len(estimates))),
    }


def holm(p_values):
    """Holm adjustment for a single prespecified family."""
    ordered = sorted(p_values, key=p_values.get)
    adjusted = {}
    previous = 0.
    for i, name in enumerate(ordered):
        previous = min(1., max(previous, (len(ordered) - i) * p_values[name]))
        adjusted[name] = previous
    return adjusted
