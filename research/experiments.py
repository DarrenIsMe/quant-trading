"""Prespecified descriptive studies with train-only cutoffs and held-out results."""

from dataclasses import dataclass
from math import ceil

import numpy as np
import pandas as pd

from research.inference import holm, moving_block_correlation, paired_association
from research.targets import walk_forward_splits, within_split


@dataclass(frozen=True)
class Question:
    letter: str
    feature: str
    definition: str
    hypothesis: str
    horizon: int | None = None

    @property
    def key(self):
        return f"{self.letter}/{self.feature}/{self.horizon}"


def _questions(selected, depths, horizons):
    for horizon in horizons:
        if "A" in selected:
            yield Question("A", "momentum", "Price divided by its rolling-window lag minus one",
                           "Recent returns and subsequent returns are positively associated.", horizon)
        if "B" in selected:
            yield Question("B", "reversion_score", "Negative trailing price z-score",
                           "Relatively low prices are followed by higher returns.", horizon)
        if "C" in selected:
            for depth in depths:
                yield Question("C", f"imbalance_{depth}", f"(bid size − ask size) / total size over top {depth} per side",
                               "Bid-heavy books are followed by higher mid-price returns.", horizon)
        if "D" in selected:
            yield Question("D", "normalized_delta", "Trailing aggressive buy minus sell volume, divided by total",
                           "Net aggressive buying is positively associated with later mid-price returns.", horizon)
            yield Question("D", "cvd_change", "Signed volume newly available since the previous book decision",
                           "Rising cumulative volume delta is associated with later mid-price returns.", horizon)
    if "E" in selected:
        yield Question("E", "volatility", "Trailing sample standard deviation of simple mid-price returns",
                       "Wider displayed spreads accompany more volatile periods.")
        yield Question("E", "trades_per_second", "Count of covered executions divided by window length in seconds",
                       "Displayed spread varies with execution activity.")


def _measure(own, cutoffs, *, block, repeats, seed, minimum):
    if own.empty:
        return {"n": 0, "status": "no covered aligned pairs"}
    x, y = own["x"].to_numpy(), own["y"].to_numpy()
    result = {
        "n": len(own), "start": own.index[0].isoformat(), "end": own.index[-1].isoformat(),
        "feature_mean": float(x.mean()), "target_mean": float(y.mean()),
    }
    if len(own) < minimum:
        result["status"] = "insufficient observations for an effect estimate"
        return result
    r = paired_association(x, y)
    result.update(status="evaluated" if r is not None else "constant series", pearson=r)
    if np.ptp(x):
        centred = x - x.mean()
        result["slope_per_feature_unit"] = float(centred @ (y - y.mean()) / (centred @ centred))
    if cutoffs is not None:
        low, high = cutoffs
        groups = {"low": x <= low, "middle": (x > low) & (x < high), "high": x >= high}
        result["bins"] = {name: {"n": int(mask.sum()), "target_mean": float(y[mask].mean()) if mask.any() else None}
                          for name, mask in groups.items()}
        lower, upper = result["bins"]["low"]["target_mean"], result["bins"]["high"]["target_mean"]
        if lower is not None and upper is not None:
            result["high_minus_low"] = upper - lower
    result["inference"] = moving_block_correlation(
        x, y, own["position"].to_numpy(), own["segment"].to_numpy(),
        block=block, repeats=repeats, seed=seed, minimum=minimum
    )
    if r is not None and result["inference"] is None:
        result["status"] = "descriptive only; insufficient usable blocks or bootstrap variation"
    return result


def _pairs(frame, question, targets, index):
    sample = frame.loc[index]
    y = (within_split(targets[question.horizon], index)["forward_simple"] if question.horizon is not None
         else sample["spread_bps"])
    x = sample[question.feature]
    if question.letter == "E":
        x = x.where(sample["eligible"])
    return pd.DataFrame({
        "x": x, "y": y, "position": frame.index.get_indexer(index), "segment": sample["segment"],
    }, index=index).replace([np.inf, -np.inf], np.nan).dropna()


def _cutoffs(pairs, minimum):
    if len(pairs) < minimum:
        return None
    low, high = pairs["x"].quantile([.2, .8])
    return [float(low), float(high)] if low < high else None


def run_experiments(frame, targets, splits, dataset, config):
    """Evaluate prespecified questions. Walk-forward validation excludes the final test block."""
    frame = frame.assign(reversion_score=-frame["price_zscore"])
    kind = dataset.metadata["kind"]
    results = []
    for q in _questions(config.experiments, config.depths, targets):
        result = {
            "id": q.key, "experiment": q.letter, "feature": q.feature, "definition": q.definition,
            "hypothesis": q.hypothesis, "null": "Population Pearson association is zero.",
            "horizon": q.horizon, "target": (
                "Concurrent spread in basis points" if q.letter == "E" else
                f"{q.horizon} candle step(s) forward simple close return" if kind == "candles" else
                f"{q.horizon}s forward simple mid-price return"
            ),
        }
        results.append(result)
        if q.feature not in frame or not frame[q.feature].notna().any() or (
                q.letter in "CDE" and kind != "recording"):
            result["status"] = "unavailable source or feature coverage"
            continue
        hop = 1 if q.horizon is None else (q.horizon if kind == "candles" else
                                           ceil((q.horizon + config.tolerance_seconds) / dataset.metadata["heat_seconds"]))
        block = max(config.block, hop + 1)
        options = dict(block=block, minimum=config.minimum, repeats=config.bootstrap,
                       seed=config.seed + len(results))
        training = _pairs(frame, q, targets, splits["train"])
        cutoffs = _cutoffs(training, config.minimum)
        result["train_cutoffs"] = cutoffs
        result["phases"] = {phase: _measure(_pairs(frame, q, targets, index), cutoffs, **options)
                           for phase, index in splits.items()}
        development = splits["train"].append(splits["validation"])
        result["walk_forward"] = []
        for early, later in walk_forward_splits(development, config.walk_folds):
            early_cutoffs = _cutoffs(_pairs(frame, q, targets, early), config.minimum)
            result["walk_forward"].append(_measure(_pairs(frame, q, targets, later), early_cutoffs, **options))
    for phase in splits:
        tests = {result["id"]: measured["p_value"] for result in results
                 if (measured := result.get("phases", {}).get(phase, {}).get("inference"))}
        adjusted = holm(tests)
        for result in results:
            if result["id"] in adjusted:
                result["phases"][phase]["inference"]["holm_p_value"] = adjusted[result["id"]]
    return results
