"""Display calculations independent of Tk and Matplotlib."""

from decimal import Decimal

from market_data.models import interval_delta
from orderflow.models import ZERO


def ladder_rows(sample, limit):
    """Asks approach the centre from above, bids move away from it below."""
    if sample is None:
        return (), ()

    def rows(levels):
        cumulative = ZERO
        result = []
        for price, quantity in levels[:limit]:
            cumulative += quantity
            result.append((price, quantity, cumulative))
        return tuple(result)

    return tuple(reversed(rows(sample.asks))), rows(sample.bids)


def price_text(price: Decimal | None):
    if price is None:
        return "—"
    whole, _, fraction = f"{price:,f}".partition(".")
    return f"{whole}.{fraction.rstrip('0').ljust(2, '0')}"


def quantity_text(quantity: Decimal):
    if ZERO < quantity < Decimal(".000001"):
        return "<0.000001"
    whole, _, fraction = f"{quantity:,.6f}".partition(".")
    fraction = fraction.rstrip("0")
    return f"{whole}.{fraction}" if fraction else whole


def candle_at(view, when):
    """Return only a candle whose actual half-open interval contains the cursor."""
    step = interval_delta(view.settings.interval)
    return next((row for row in view.candles if row.candle.open_time <= when < row.candle.open_time + step), None)


def cvd_points(view):
    """Plot state at candle boundaries, plus the exact coherent snapshot endpoint."""
    if view.cvd is None or view.at is None:
        return ()
    step = interval_delta(view.settings.interval)
    rows = []
    last_open = None
    for row in view.candles:
        if row.cvd is None:
            continue
        start = row.candle.open_time
        if last_open is not None and start > last_open + step:
            rows.append((last_open + step, None))
        at = start + step if row.candle.is_closed else max(start, view.at)
        rows.append((at, row.cvd))
        last_open = start

    at = max(view.at, rows[-1][0]) if rows else view.at
    if not rows or rows[-1] != (at, view.cvd):
        if rows and (at - rows[-1][0] > step or view.coverage != "verified"):
            # The marker still reconciles with the header, without interpolating a gap.
            rows.append((at, None))
        rows.append((at, view.cvd))
    return tuple(rows)
