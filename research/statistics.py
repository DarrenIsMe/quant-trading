"""Return and descriptive statistics without implicit filling or annualisation."""

import numpy as np
import pandas as pd


def series(values):
    """Non-finite inputs are unavailable. Preserve a Series' index."""
    return pd.Series(values, dtype=float).replace([np.inf, -np.inf], np.nan)


def _positive_prices(prices, periods):
    if type(periods) is not int or periods < 1:
        raise ValueError("Lag periods must be a positive integer")
    price = series(prices)
    return price.where(price > 0)


def simple_returns(prices, periods=1):
    price = _positive_prices(prices, periods)
    return price / price.shift(periods) - 1


def log_returns(prices, periods=1):
    return np.log(_positive_prices(prices, periods)).diff(periods)


def cumulative_returns(returns):
    """Compound an ordered path. An unresolved gap breaks the path."""
    growth = 1 + series(returns)
    return growth.where(growth >= 0).cumprod(skipna=False) - 1


def arithmetic_mean(values):
    return series(values).mean()


def geometric_mean(returns):
    """Per-observation growth rate of valid simple returns."""
    growth = 1 + series(returns).dropna()
    if growth.empty or (growth < 0).any():
        return np.nan
    if (growth == 0).any():
        return -1.0
    return np.expm1(np.log(growth).mean())


def variance(values, ddof=1):
    return series(values).var(ddof=ddof)


def standard_deviation(values, ddof=1):
    return series(values).std(ddof=ddof)


def rolling_mean(values, window):
    return series(values).rolling(window, min_periods=window).mean()


def rolling_volatility(returns, window, ddof=1):
    """Volatility in return units per observation interval."""
    return series(returns).rolling(window, min_periods=window).std(ddof=ddof)


def exponentially_weighted(values, span):
    """Recursive mean and bias-corrected standard deviation."""
    weighted = series(values).ewm(span=span, adjust=False, min_periods=span, ignore_na=False)
    return pd.DataFrame({"mean": weighted.mean(), "std": weighted.std(bias=False)}).where(
        series(values).notna(), axis=0
    )


def quantiles(values, probabilities=(.05, .25, .5, .75, .95)):
    return series(values).quantile(list(probabilities), interpolation="linear")


def z_scores(values, window=None, ddof=1):
    x = series(values)
    mean = x.mean() if window is None else rolling_mean(x, window)
    std = x.std(ddof=ddof) if window is None else rolling_volatility(x, window, ddof)
    if window is None and (pd.isna(std) or std == 0):
        return x * np.nan
    return ((x - mean) / std).replace([np.inf, -np.inf], np.nan)


def covariance(left, right, ddof=1):
    return series(left).cov(series(right), ddof=ddof)


def pearson(left, right):
    paired = pd.concat([series(left), series(right)], axis=1).dropna()
    if len(paired) < 2 or (paired.nunique() < 2).any():
        return np.nan
    return paired.iloc[:, 0].corr(paired.iloc[:, 1])


def spearman(left, right):
    """Pearson correlation of average ranks on complete pairs."""
    ranked = pd.concat([series(left), series(right)], axis=1).dropna().rank()
    return pearson(ranked.iloc[:, 0], ranked.iloc[:, 1])


def autocorrelation(values, lags):
    x = series(values)
    return pd.Series({lag: pearson(x, x.shift(lag)) for lag in lags}, dtype=float)


def downside_volatility(returns, target=0):
    """Root mean square shortfall. Above-target observations contribute zero."""
    shortfall = (series(returns) - target).clip(upper=0)
    return np.sqrt(shortfall.pow(2).mean())


def return_distribution(returns):
    x = series(returns)
    return {
        "n": int(x.count()), "mean": arithmetic_mean(x), "geometric_mean": geometric_mean(x),
        "std": standard_deviation(x), "variance": variance(x),
        "downside_volatility": downside_volatility(x),
        "quantiles": {str(p): value for p, value in quantiles(x).items()},
    }
