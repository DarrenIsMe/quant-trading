"""Time and price grid for sampled resting liquidity."""

from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal

from market_data.models import EPOCH

from orderflow.models import ZERO, BookSample, Settings, price_bucket


@dataclass(frozen=True)
class HeatColumn:
    time: datetime
    state: str
    amounts: tuple[Decimal | None, ...]
    last_price: Decimal | None = None
    observed_at: datetime | None = None


@dataclass(frozen=True)
class HeatGrid:
    prices: tuple[Decimal, ...]
    columns: tuple[HeatColumn, ...]


def heat_grid(samples: tuple[BookSample, ...], settings: Settings) -> HeatGrid:
    """None is outside the observed price range. Decimal zero is observed empty."""
    if not samples:
        return HeatGrid((), ())
    step = timedelta(seconds=settings.heat_seconds)
    slots = {((sample.slot_at or sample.at) - EPOCH) // step: sample for sample in samples}
    last = max(slots)
    first = max(min(slots), last - settings.heat_samples + 1)
    recent = next((item for item in reversed(samples) if item.bids or item.asks), None)
    if recent is None:
        return HeatGrid((), tuple(
            HeatColumn(EPOCH + slot * step, slots[slot].status if slot in slots else "missing", (),
                       observed_at=slots[slot].at if slot in slots else None)
            for slot in range(first, last + 1)
        ))

    bid = recent.bids[0][0] if recent.bids else recent.asks[0][0]
    ask = recent.asks[0][0] if recent.asks else bid
    center = price_bucket((bid + ask) / 2, settings.bucket)
    observed = [price for slot, sample in slots.items() if slot >= first and sample.status == "live"
                for price, _ in (*sample.bids, *sample.asks)]
    low = max(ZERO, price_bucket(min(observed, default=center), settings.bucket) - settings.bucket)
    high = price_bucket(max(observed, default=center), settings.bucket) + settings.bucket
    count = int((high - low) / settings.bucket) + 1
    if count > settings.heat_range:
        count = settings.heat_range
        low = max(low, center - settings.bucket * (count // 2))
        low = min(low, high - settings.bucket * (count - 1))
    prices = tuple(low + i * settings.bucket for i in range(count))
    columns = []
    for slot in range(first, last + 1):
        at = EPOCH + slot * step
        sample = slots.get(slot)
        if sample is None or sample.status != "live":
            columns.append(HeatColumn(at, sample.status if sample else "missing", (None,) * len(prices),
                                      observed_at=sample.at if sample else None))
            continue

        amounts: dict[Decimal, Decimal] = {}
        for price, quantity in (*sample.bids, *sample.asks):
            bucket = price_bucket(price, settings.bucket)
            amounts[bucket] = amounts.get(bucket, ZERO) + quantity
        values = []
        for price in prices:
            # A straddling boundary bucket can hide levels beyond the sample.
            below = sample.bid_truncated and price <= sample.bids[-1][0]
            above = sample.ask_truncated and price + settings.bucket > sample.asks[-1][0]
            values.append(None if below or above else amounts.get(price, ZERO))
        columns.append(HeatColumn(at, "live", tuple(values), sample.last_price, sample.at))
    return HeatGrid(prices, tuple(columns))
