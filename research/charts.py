"""Produce static research figures with an offscreen Matplotlib backend."""

import numpy as np
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.figure import Figure

from research.statistics import pearson


def _panels():
    figure = Figure(figsize=(11, 7), layout="constrained")
    FigureCanvasAgg(figure)
    return figure, figure.subplots(2, 2).ravel()


def _save(figure, path):
    figure.savefig(path, dpi=125, metadata={"Software": "quant-trading research"})


def _unavailable(axis, title):
    axis.set_title(title)
    axis.text(.5, .5, "Unavailable in this sample", transform=axis.transAxes,
              horizontalalignment="center", verticalalignment="center")
    axis.set_xticks([])
    axis.set_yticks([])


def make_charts(path, frame, train, targets, symbol):
    """Plot data coverage overall and exploratory associations on training data only."""
    names = []
    figure, axes = _panels()
    figure.suptitle(f"{symbol} · market observations and coverage")
    axes[0].plot(frame.index, frame["price"], linewidth=.8, color="#12647b")
    axes[0].set_title("Observed closing or mid-price")
    axes[0].set_ylabel(symbol.split("-")[1])
    if frame["volume"].notna().any():
        axes[1].plot(frame.index, frame["volume"], linewidth=.7, color="#46768a")
        axes[1].set_title("Executed volume per observation window")
        axes[1].set_ylabel(symbol.split("-")[0])
    else:
        _unavailable(axes[1], "Executed volume")
    vol = frame["volatility"]
    axes[2].plot(frame.index, vol * 100, linewidth=.8, color="#974d43")
    axes[2].set_title("Trailing volatility per sampling interval")
    axes[2].set_ylabel("%")
    coverage = frame["coverage"].value_counts().sort_index().to_dict()
    if gaps := int(frame["missing_before"].sum()):
        coverage["missing slots"] = gaps
    axes[3].bar(list(coverage), list(coverage.values()), color="#4e7290")
    axes[3].set_title("Observation coverage")
    axes[3].tick_params(axis="x", labelrotation=20)
    for axis in axes[:3]:
        axis.tick_params(axis="x", labelrotation=25)
        axis.set_xlabel("UTC decision time")
    names.append("market-and-coverage.png")
    _save(figure, path / names[-1])

    figure, axes = _panels()
    figure.suptitle(f"{symbol} · return and feature distributions · training sample")
    returns = train["return"].dropna()
    if returns.empty:
        _unavailable(axes[0], "Simple returns")
    else:
        axes[0].hist(100 * returns, bins=35, color="#447c95")
        axes[0].set(title="Simple returns", xlabel="Return (%)", ylabel="Observations")
    candidates = ["momentum", "volatility", "normalized_delta", "imbalance_5", "spread_bps"]
    feature = next((name for name in reversed(candidates) if name in train and train[name].notna().any()), None)
    if feature:
        axes[1].hist(train[feature].dropna(), bins=30, color="#527990")
        axes[1].set(title="Feature distribution", xlabel=feature, ylabel="Observations")
    else:
        _unavailable(axes[1], "Feature distribution")
    data = train[[name for name in ["return", "price_zscore", *candidates] if name in train]].dropna(axis=1, how="all")
    if data.shape[1] > 1:
        corr = data.corr(min_periods=3)
        heat = axes[2].imshow(corr, cmap="RdBu_r", vmin=-1, vmax=1)
        axes[2].set_xticks(range(len(corr)), corr.columns, rotation=35, ha="right", fontsize=7)
        axes[2].set_yticks(range(len(corr)), corr.index, fontsize=7)
        axes[2].set_title("Pearson correlations · pairwise observations")
        figure.colorbar(heat, ax=axes[2], fraction=.055)
    else:
        _unavailable(axes[2], "Pearson correlations")
    lags = range(1, min(20, len(train) // 3) + 1)
    acf = [pearson(train["return"], train.groupby("segment")["return"].shift(lag)) for lag in lags]
    axes[3].bar(lags, acf, color="#668f9f")
    axes[3].set(title="Return autocorrelation", xlabel="Lag (observations)", ylabel="Pearson r")
    names.append("distributions-and-dependence.png")
    _save(figure, path / names[-1])

    figure, axes = _panels()
    figure.suptitle(f"{symbol} · exploratory relationships · training sample")
    horizon = next(iter(targets), None)
    y = targets[horizon]["forward_simple"] if horizon is not None else None
    relationship_features = ([name for name in ("imbalance_5", "normalized_delta", "momentum", "price_zscore")
                              if name in train and train[name].notna().any()])
    for i, fallback in enumerate(("Feature versus forward returns", "Second feature versus forward returns")):
        if y is None or i >= len(relationship_features) or y.notna().sum() == 0:
            _unavailable(axes[i], fallback)
            continue
        x = relationship_features[i]
        axes[i].scatter(train[x], 100 * y, s=8, alpha=.35, color="#34748c")
        axes[i].set(title=f"{x} and subsequent return", xlabel=x, ylabel=f"Forward return (%) · horizon {horizon}")
    hourly = train["return"].groupby(train.index.hour).agg(["mean", "count"]).dropna()
    if len(hourly) > 1:
        axes[2].bar(hourly.index, hourly["mean"] * 100, color="#648d97")
        axes[2].set(title="Time-of-day behaviour", xlabel="UTC decision hour", ylabel="Mean return (%)")
    else:
        _unavailable(axes[2], "Time of day · intraday data required")
    if "spread_bps" in train and train["spread_bps"].notna().any():
        outcome, unit = train["spread_bps"], "Mean spread (bps)"
    else:
        outcome, unit = (100 * y if y is not None else None), "Mean forward return (%)"
    if train["volatility"].nunique() >= 3 and outcome is not None and outcome.notna().any():
        q = train["volatility"].quantile([.33, .67])
        if q.iloc[0] < q.iloc[1]:
            segments = np.digitize(train["volatility"], q)
            valid = train["volatility"].notna().to_numpy()
            groups = [outcome.iloc[np.flatnonzero(valid & (segments == i))].mean() for i in range(3)]
            axes[3].bar(["Low", "Middle", "High"], groups, color="#6f8e9f")
            axes[3].set(title="Training volatility regimes", xlabel="Trailing volatility tercile",
                        ylabel=unit)
        else:
            _unavailable(axes[3], "Volatility regimes")
    else:
        _unavailable(axes[3], "Volatility regimes")
    names.append("relationships-and-regimes.png")
    _save(figure, path / names[-1])
    return names
