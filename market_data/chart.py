"""Plot OHLC candles and base-asset volume from local data."""

from datetime import UTC
from pathlib import Path

from matplotlib.dates import AutoDateLocator, ConciseDateFormatter, date2num
from matplotlib.figure import Figure

from market_data.models import INTERVAL_SECONDS


def save_candlestick_chart(candles, path):
    if not candles:
        raise ValueError("No candles available to chart")
    symbol, interval = candles[0].symbol, candles[0].interval
    if any((candle.symbol, candle.interval) != (symbol, interval) for candle in candles):
        raise ValueError("Chart one product and interval at a time")

    figure = Figure(figsize=(12, 7), layout="constrained")
    price_axes, volume_axes = figure.subplots(
        2, 1, sharex=True, gridspec_kw={"height_ratios": [3, 1]}
    )
    width = INTERVAL_SECONDS[interval] / 86400 * 0.72
    times = date2num([candle.open_time for candle in candles])
    colors = ["#18775B" if candle.close >= candle.open else "#AD3E46" for candle in candles]

    for timestamp, candle, color in zip(times, candles, colors, strict=True):
        low, high = float(candle.low), float(candle.high)
        opening, closing = float(candle.open), float(candle.close)
        price_axes.vlines(timestamp, low, high, color=color, linewidth=1)
        if opening == closing:
            price_axes.hlines(opening, timestamp - width / 2, timestamp + width / 2, color=color)
        else:
            price_axes.bar(timestamp, abs(closing - opening), width, bottom=min(opening, closing),
                           color=color, zorder=3)

    volume_axes.bar(times, [float(candle.volume) for candle in candles], width, color=colors)
    base, quote = symbol.split("-")
    price_axes.set_title(f"{symbol} · {interval} candles")
    price_axes.set_ylabel(f"Price ({quote})")
    volume_axes.set_ylabel(f"Volume ({base})")
    volume_axes.set_xlabel("Candle open (UTC)")
    locator = AutoDateLocator(tz=UTC)
    volume_axes.xaxis.set_major_locator(locator)
    volume_axes.xaxis.set_major_formatter(ConciseDateFormatter(locator, tz=UTC))
    for axes in (price_axes, volume_axes):
        axes.grid(axis="y", alpha=0.25)
        axes.set_axisbelow(True)

    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    figure.savefig(path, dpi=150)
