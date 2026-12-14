"""Incremental trade analytics and bounded research views."""

from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import Decimal

from market_data.models import Candle, decimal_value, interval_delta, parse_utc, window_start

from orderflow.models import (
    MAX_PRICE_BUCKETS, PROFILE_CAPACITY, ZERO, BookSample, Event, ReceivedTrade, Settings, price_bucket,
)


@dataclass(frozen=True)
class Volume:
    buy: Decimal = ZERO
    sell: Decimal = ZERO

    @property
    def total(self):
        return self.buy + self.sell

    @property
    def delta(self):
        return self.buy - self.sell

    @property
    def imbalance(self):
        return self.delta / self.total if self.total else None

    def add(self, trade):
        if trade.aggressor_side == "buy":
            return Volume(self.buy + trade.quantity, self.sell)
        return Volume(self.buy, self.sell + trade.quantity)


@dataclass
class TradeBar:
    start: datetime
    first: tuple
    last: tuple
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: Volume = field(default_factory=Volume)
    levels: dict[Decimal, Volume] | None = field(default_factory=dict)
    session_delta: Decimal = ZERO
    in_session: bool = False

    @classmethod
    def first_trade(cls, start, trade):
        key = trade.timestamp, trade.trade_id
        price = trade.price
        return cls(start, key, key, price, price, price, price)

    def add(self, trade, bucket, in_session):
        key = trade.timestamp, trade.trade_id
        self.high = max(self.high, trade.price)
        self.low = min(self.low, trade.price)
        if key < self.first:
            self.first, self.open = key, trade.price
        if key > self.last:
            self.last, self.close = key, trade.price
        self.volume = self.volume.add(trade)
        if in_session:
            self.in_session = True
            self.session_delta += trade.quantity if trade.aggressor_side == "buy" else -trade.quantity

        if self.levels is not None:
            price = price_bucket(trade.price, bucket)
            if price not in self.levels and len(self.levels) >= MAX_PRICE_BUCKETS:
                self.levels = None
            else:
                self.levels[price] = self.levels.get(price, Volume()).add(trade)


@dataclass(frozen=True)
class CandleView:
    candle: Candle
    volume: Volume | None
    coverage: str
    cvd: Decimal | None = None
    footprint: tuple[tuple[Decimal, Volume], ...] | None = None


@dataclass(frozen=True)
class Profile:
    levels: tuple[tuple[Decimal, Volume], ...]
    poc: Decimal | None
    coverage: str

    @property
    def volume(self):
        return sum((item.total for _, item in self.levels), ZERO)


@dataclass(frozen=True)
class FlowView:
    mode: str
    settings: Settings
    at: datetime | None
    connection: str
    coverage: str
    coverage_detail: str
    gaps: int
    last_trade: ReceivedTrade | None
    tape: tuple[ReceivedTrade, ...]
    trades_applied: int
    candles: tuple[CandleView, ...]
    cvd: Decimal | None
    cvd_started: datetime | None
    profile: Profile
    books: tuple[BookSample, ...]
    recording: str = ""
    playback: str = ""
    notices: tuple[tuple[datetime, str, str], ...] = ()

    def time_and_sales(self, minimum=ZERO):
        return tuple(item for item in reversed(self.tape) if item.trade.quantity >= minimum)


class Analytics:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.step = interval_delta(settings.interval)
        self.now = None
        self.anchor = None
        self.confirmed = None
        self.coverage = "uncertain"
        self.detail = "Waiting for a trade baseline"
        self.connection = "Loading"
        self.gap_range = None
        self.gap_count = 0
        self.bars: dict[datetime, TradeBar] = {}
        self.notices = deque(maxlen=80)
        self._cutoff = None
        self.history: dict[datetime, Candle] = {}
        self.tape = deque(maxlen=settings.tape)
        self.profile_trades = deque()
        self.profile_lost_through = None
        self.books = deque(maxlen=settings.heat_samples)
        self.last_trade = None
        self.last_id = 0
        self.count = 0
        self.session_time = None
        self.cvd_total = ZERO
        self.retired_delta = ZERO
        self.cvd_invalid = False

    def _prune(self, force=False):
        if self.now is None:
            return
        first = window_start(self.now, self.step) - (self.settings.candles - 1) * self.step
        if force or first != self._cutoff:
            self._cutoff = first
            for start in tuple(self.bars):
                if start < first:
                    self.retired_delta += self.bars.pop(start).session_delta
            for start in tuple(self.history):
                if start < first:
                    del self.history[start]

        cutoff = self.now - timedelta(seconds=self.settings.profile_seconds)
        while self.profile_trades and self.profile_trades[0].timestamp < cutoff:
            self.profile_trades.popleft()

    def _trade(self, item):
        trade = item.trade
        if trade.symbol != self.settings.symbol:
            raise ValueError("Event product does not match analytics product")
        # The sequencer emits an ascending ID stream. This guard also protects replay.
        if trade.trade_id <= self.last_id:
            return
        self.last_id = trade.trade_id
        self.count += 1
        self.tape.append(item)
        key = trade.timestamp, trade.trade_id
        if self.last_trade is None or key > (self.last_trade.trade.timestamp, self.last_trade.trade.trade_id):
            self.last_trade = item

        start = window_start(trade.timestamp, self.step)
        first = window_start(self.now, self.step) - (self.settings.candles - 1) * self.step
        if self.session_time is None:
            self.session_time = trade.timestamp
        delta = trade.quantity if trade.aggressor_side == "buy" else -trade.quantity
        self.cvd_total += delta
        if start < first:
            self.retired_delta += delta
        else:
            if start not in self.bars:
                self.bars[start] = TradeBar.first_trade(start, trade)
            self.bars[start].add(trade, self.settings.bucket, True)

        if trade.timestamp >= self.now - timedelta(seconds=self.settings.profile_seconds):
            if len(self.profile_trades) == PROFILE_CAPACITY:
                removed = self.profile_trades.popleft().timestamp
                self.profile_lost_through = max(self.profile_lost_through or removed, removed)
            self.profile_trades.append(trade)

    def apply(self, event: Event):
        self.now = max(self.now or event.at, event.at)
        data = event.data
        match event.kind:
            case "trade":
                self._trade(ReceivedTrade.from_payload(data))
            case "book":
                self.books.append(BookSample.from_payload(event.at, data))
            case "anchor":
                self.anchor = parse_utc(data["from"])
                self.session_time = self.session_time or self.anchor
            case "coverage":
                self.coverage, self.detail = data["status"], data["detail"]
                if data.get("through"):
                    confirmed = parse_utc(data["through"])
                    self.confirmed = max(self.confirmed or confirmed, confirmed)
            case "gap":
                start = parse_utc(data["from"])
                self.gap_count += 1
                self.gap_range = (
                    min(start, self.gap_range[0]) if self.gap_range else start,
                    max(event.at, start, self.gap_range[1]) if self.gap_range else max(event.at, start),
                )
                self.coverage, self.detail = "incomplete", data["reason"]
                self.cvd_invalid = True
            case "connection":
                self.connection = data["status"]
            case "reset_cvd":
                self.session_time = event.at
                self.cvd_total = self.retired_delta = ZERO
                self.cvd_invalid = False
                for bar in self.bars.values():
                    bar.session_delta = ZERO
                    bar.in_session = False
            case "history":
                for row in data["candles"]:
                    start, opening, high, low, close, volume = row
                    start = parse_utc(start)
                    self.history[start] = Candle(
                        self.settings.symbol, self.settings.interval, start,
                        *map(decimal_value, (opening, high, low, close, volume)), "coinbase", True,
                    )
            case "recovery" | "clock":
                pass
            case _:
                raise ValueError(f"Unknown recording event: {event.kind}")
        if event.kind in ("connection", "gap", "recovery", "reset_cvd"):
            message = data.get("reason") or data.get("detail") or data.get("status") or "CVD session reset"
            self.notices.append((event.at, event.kind, message))
        self._prune(force=event.kind == "history")

    def _coverage(self, start, end):
        if self.anchor is None:
            return "uncertain"
        if start < self.anchor or self.gap_range and start <= self.gap_range[1] and end > self.gap_range[0]:
            return "incomplete"
        if self.confirmed is None or end > self.confirmed:
            return "uncertain"
        return "verified"

    def candles(self):
        rows = [
            CandleView(candle, None, "exchange history") for start, candle in self.history.items()
            if start not in self.bars and (self.anchor is None or start + self.step <= self.anchor)
        ]
        cvd = self.retired_delta
        starts = sorted(self.bars)
        for index, start in enumerate(starts):
            bar = self.bars[start]
            end = start + self.step
            cvd += bar.session_delta
            candle = Candle(
                self.settings.symbol, self.settings.interval, start, bar.open, bar.high, bar.low,
                bar.close, bar.volume.total, "trades", end <= self.now,
            )
            footprint = None
            if bar.levels is not None and index >= len(starts) - 12:
                footprint = tuple(sorted(bar.levels.items()))
            rows.append(CandleView(candle, bar.volume, self._coverage(start, end),
                                   cvd if bar.in_session and not self.cvd_invalid else None, footprint))
        return tuple(sorted(rows, key=lambda row: row.candle.open_time)[-self.settings.candles:])

    def profile(self):
        if self.now is None:
            return Profile((), None, "uncertain")
        # A slightly fast exchange clock must not drop an execution already in hand.
        end = max(self.now, self.last_trade.trade.timestamp) if self.last_trade else self.now
        start = end - timedelta(seconds=self.settings.profile_seconds)
        volume = {}
        for trade in self.profile_trades:
            if start <= trade.timestamp <= end:
                price = price_bucket(trade.price, self.settings.bucket)
                volume[price] = volume.get(price, Volume()).add(trade)
        levels = tuple(sorted(volume.items()))
        poc = max(levels, key=lambda item: (item[1].total, -item[0]))[0] if levels else None
        coverage = self._coverage(start, end)
        if self.profile_lost_through is not None and self.profile_lost_through >= start:
            coverage = "incomplete · retention limit"
        return Profile(levels, poc, coverage)

    def snapshot(self, mode, *, recording="", playback=""):
        return FlowView(
            mode, self.settings, self.now, self.connection, self.coverage, self.detail, self.gap_count,
            self.last_trade, tuple(self.tape), self.count, self.candles(),
            None if self.cvd_invalid or self.session_time is None else self.cvd_total,
            self.session_time, self.profile(), tuple(self.books), recording, playback, tuple(self.notices),
        )
