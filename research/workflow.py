"""Run a deterministic research specification and save versioned outputs."""

from collections import Counter
from dataclasses import asdict, dataclass
from datetime import timedelta
from math import isfinite
from pathlib import Path
import json
import platform

import matplotlib
import numpy as np
import pandas as pd

from market_data.models import interval_delta, parse_utc
from research.charts import make_charts
from research.data import load_dataset
from research.experiments import run_experiments
from research.features import build_features
from research.statistics import return_distribution
from research.targets import chronological_splits, forward_targets, within_split


@dataclass(frozen=True)
class ResearchConfig:
    dataset: str
    kind: str
    product: str | None = None
    start: str | None = None
    end: str | None = None
    sampling_seconds: int | None = None
    window: int = 20
    lag: int = 1
    flow_seconds: int = 5
    depths: tuple = (1, 5, 10)
    horizons: tuple | None = None
    tolerance_seconds: float = .25
    experiments: tuple = ("A", "B", "C", "D", "E")
    seed: int = 17
    bootstrap: int = 499
    block: int = 20
    minimum: int = 100
    train_fraction: float = .60
    validation_fraction: float = .20
    walk_folds: int = 0

    def __post_init__(self):
        if self.kind not in ("candles", "trades", "recording") or not self.dataset:
            raise ValueError("Choose a dataset and kind: candles, trades or recording")
        if self.horizons is None:
            object.__setattr__(self, "horizons", (1, 5, 15) if self.kind == "candles" else (1, 5, 10, 60))
        for key in ("depths", "horizons", "experiments"):
            object.__setattr__(self, key, tuple(dict.fromkeys(getattr(self, key))))
            if not getattr(self, key):
                raise ValueError(f"Empty {key} configuration")
        numbers = (self.window, self.lag, self.flow_seconds, self.bootstrap, self.block, self.minimum,
                   *self.depths, *self.horizons)
        if any(type(number) is not int or number < 1 for number in numbers):
            raise ValueError("Window, bootstrap, sample, depth and horizon counts must be positive integers")
        if self.sampling_seconds is not None and (type(self.sampling_seconds) is not int or self.sampling_seconds < 1):
            raise ValueError("Sampling seconds must be a positive integer")
        if self.window < 2 or self.block < 2 or self.bootstrap < 99 or self.minimum < 10:
            raise ValueError("Use a window and block of at least 2, at least 99 bootstrap draws and at least 10 observations")
        if type(self.seed) is not int or self.seed < 0 or type(self.walk_folds) is not int or self.walk_folds < 0:
            raise ValueError("Seed and walk-forward folds must be nonnegative integers")
        if not set(self.experiments) <= set("ABCDE"):
            raise ValueError("Experiments are A, B, C, D and E")
        if not isfinite(self.tolerance_seconds) or self.tolerance_seconds < 0:
            raise ValueError("Tolerance must be finite and nonnegative")
        if self.start and self.end and parse_utc(self.start) >= parse_utc(self.end):
            raise ValueError("Research start must precede end")


def _json_value(item):
    if isinstance(item, dict):
        return {key: _json_value(value) for key, value in item.items()}
    if isinstance(item, (tuple, list)):
        return [_json_value(value) for value in item]
    if isinstance(item, np.generic):
        return _json_value(item.item())
    if isinstance(item, float) and not isfinite(item):
        return None
    return item


def _write_json(path, value):
    path.write_text(json.dumps(_json_value(value), indent=2, sort_keys=True, allow_nan=False) + "\n", encoding="utf-8")


def _iso_range(index):
    return [index[0].isoformat(), index[-1].isoformat()] if len(index) else []


def _report(path, report):
    data = report["dataset"]
    lines = [
        "# Quantitative research results", "",
        f"{data['symbol']} · {data['venue']} · {data['source']}", "",
        f"Decision period UTC: {' to '.join(report['period'])}. Total observations: {report['rows']}.", "",
        "Coverage and data limits", "",
        *(f"- {note}" for note in report["warnings"]), "",
        "Tests use paired moving-block bootstrap where enough consecutive observations exist. "
        "Holm adjustment is per phase across the reported hypothesis family. "
        "Return observations can share future price movements.", "",
        "| Experiment | Phase | n | Pearson r | 95% block interval | Holm p | Status |",
        "| --- | --- | ---: | ---: | --- | ---: | --- |",
    ]
    for experiment in report["experiments"]:
        if "phases" not in experiment:
            lines.append(f"| {experiment['id']} | — | 0 | — | — | — | {experiment['status']} |")
        for phase, row in experiment.get("phases", {}).items():
            inference = row.get("inference") or {}
            interval = inference.get("ci95")
            ci = " to ".join(f"{x:.3f}" for x in interval) if interval else "—"
            r = "—" if row.get("pearson") is None else f"{row['pearson']:.3f}"
            p = f"{inference['holm_p_value']:.3f}" if "holm_p_value" in inference else "—"
            lines.append(f"| {experiment['id']} | {phase} | {row['n']} | {r} | {ci} | {p} | {row['status']} |")
    lines.extend(("", "Definitions, bins, slope estimates, split dates, configuration and input hashes are in results.json.", ""))
    path.write_text("\n".join(lines), encoding="utf-8")


def run_research(config, output):
    dataset = load_dataset(config.dataset, kind=config.kind, product=config.product)
    frame = build_features(dataset, window=config.window, lag=config.lag, flow_seconds=config.flow_seconds,
                           depths=config.depths, sampling_seconds=config.sampling_seconds)
    # Compute causal lookbacks before selecting dates. Labels are confined to the selected range.
    if config.start:
        frame = frame.loc[frame.index >= parse_utc(config.start)]
    if config.end:
        frame = frame.loc[frame.index < parse_utc(config.end)]
    if frame.empty:
        raise ValueError("No research observations in the selected date range")
    seconds = int(interval_delta(dataset.metadata["interval"]) / timedelta(seconds=1)) if config.kind == "candles" else None
    targets = forward_targets(frame, config.horizons, seconds_per_step=seconds,
                              tolerance_seconds=0 if seconds else config.tolerance_seconds)
    splits = chronological_splits(frame.index, train_fraction=config.train_fraction,
                                  validation_fraction=config.validation_fraction)
    results = run_experiments(frame, targets, splits, dataset, config)
    warnings = [*dataset.warnings, "Effect sizes concern observed prices and exclude fees, fills, slippage and impact."]
    if config.kind == "candles":
        warnings.append("Executed aggressor classification and sampled book metrics require a separate recording.")
    coverage = dict(Counter(frame["coverage"]))
    missing = int(frame["missing_before"].sum())
    warnings.append(f"Observed coverage {coverage}; {missing} inferred missing grid slots between observations.")
    train = frame.loc[splits["train"]]
    report = {
        "schema": 1, "environment": {"python": platform.python_version(), "platform": platform.platform(),
                                     "numpy": np.__version__, "pandas": pd.__version__,
                                     "matplotlib": matplotlib.__version__},
        "config": asdict(config), "dataset": dataset.metadata, "period": _iso_range(frame.index), "rows": len(frame),
        "splits": {name: {"n": len(index), "period": _iso_range(index)} for name, index in splits.items()},
        "coverage": coverage, "missing_slots": missing, "warnings": warnings,
        "returns": return_distribution(frame["return"]), "experiments": results,
    }
    destination = Path(output)
    destination.mkdir(exist_ok=False, parents=True)
    frame.to_csv(destination / "features.csv")
    for horizon, target in targets.items():
        target.to_csv(destination / f"targets-{horizon}.csv")
    if not dataset.events.empty:
        dataset.events.to_csv(destination / "coverage-events.csv", index=False)
    report["charts"] = make_charts(destination, frame, train,
                                   {k: within_split(t, train.index) for k, t in targets.items()},
                                   dataset.metadata["symbol"])
    _write_json(destination / "config.json", asdict(config))
    _write_json(destination / "results.json", report)
    _report(destination / "report.md", report)
    return _json_value(report)
