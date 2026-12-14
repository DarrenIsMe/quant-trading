"""Coinbase Exchange ingestion and bounded REST reconciliation."""

import asyncio
import json
from contextlib import asynccontextmanager
from datetime import UTC, datetime

from websockets.asyncio.client import connect
from websockets.exceptions import WebSocketException

from market_data.coinbase import ExchangeError, closed_candle_range, fetch_candles, fetch_trades, normalize_trade
from market_data.models import parse_utc
from orderbook.coinbase import URL, CoinbaseSession, ProtocolError, SubscriptionError

from orderflow.integrity import TradeSequence
from orderflow.models import BookSample, Event, ReceivedTrade
from orderflow.performance import NS_PER_MS, Performance

CHANNELS = ("matches", "heartbeat", "level2_batch")


class LiveFeed:
    def __init__(self, settings, emit, *, recent_trades=fetch_trades, historical_candles=fetch_candles,
                 performance=None):
        self.settings = settings
        self.emit = emit
        self.perf = performance if performance is not None else Performance()
        self.latest_receipt_ns = None
        self.trade_receipt_ns = None
        self.recent_trades = recent_trades
        self.historical_candles = historical_candles
        self.symbol = settings.symbol
        self.sequence = TradeSequence(self.symbol, settings.recovery_limit)
        self.session = CoinbaseSession(self.symbol)
        self.connected = False
        self.heartbeat = None
        self.anchor_time = None
        self.last_trade_time = None
        self._coverage = None
        self._recovery = None
        self._history = None
        self._attempts = 0
        self._verify_from = 0

    def _event(self, at, kind, **payload):
        self.emit(Event(at, kind, payload))

    def _commit(self, items, at):
        for item in items:
            stamp = item.trade.timestamp
            self.last_trade_time = max(self.last_trade_time or stamp, stamp)
            self.emit(Event(at, "trade", item.payload()))
            self.perf.count(f"accepted {item.source} trades")
            if item.receipt_ns is not None:
                self.latest_receipt_ns = max(self.latest_receipt_ns or 0, item.receipt_ns)
                self.perf.duration("trade receipt to commit ms", item.receipt_ns)
                self.trade_receipt_ns = max(item.receipt_ns, self.trade_receipt_ns or item.receipt_ns)
            elif item.source == "rest":
                self.perf.observe("recovered trade age ms", (item.received_at - stamp).total_seconds() * 1_000)

    def _set_coverage(self, at, status, detail, through=None):
        state = status, detail, through
        if state != self._coverage:
            self._coverage = state
            self._event(at, "coverage", status=status, detail=detail,
                        through=through.isoformat() if through else None)

    def _assess(self, at):
        if not self.connected:
            self._set_coverage(at, "uncertain", "Connection lost or connecting")
        elif self.sequence.gap:
            first, last = self.sequence.gap
            # Report one state per gap start instead of recording a new status for every subsequent trade.
            if not self._coverage or not self._coverage[1].startswith("Reconciling"):
                self._set_coverage(at, "uncertain", f"Reconciling trade IDs {first}–{last}")
        elif self.heartbeat and self.sequence.cursor is not None and (
            self._verify_from <= self.heartbeat[0] <= self.sequence.cursor
        ):
            self._set_coverage(at, "verified", f"Contiguous through heartbeat ID {self.heartbeat[0]}",
                               self.heartbeat[1])
        else:
            self._set_coverage(at, "uncertain", "Waiting for heartbeat confirmation")

    def _anchor_or_target(self, trade_id, exchange_time, at):
        if self.sequence.cursor is None:
            self.anchor_time = exchange_time
            self._event(at, "anchor", **{"from": exchange_time.isoformat()})
        self._commit(self.sequence.anchor(trade_id), at)

    def _invalidate(self, at, reason):
        # Conservatively extend the affected interval back to the last trusted trade.
        start = self.last_trade_time or self.anchor_time or at
        self._event(at, "gap", reason=reason, **{"from": start.isoformat()})
        self._coverage = None

    def _give_up(self, at, reason):
        gap = self.sequence.gap
        if gap:
            self._verify_from = max(self._verify_from, gap[1])
            self._invalidate(at, f"{reason} (IDs {gap[0]}–{gap[1]})")
            self._commit(self.sequence.abandon(gap[1]), at)
            self._attempts = 0

    def receive(self, raw, at):
        received_ns = self.perf.clock()
        parse_ns = 0
        self.perf.count("websocket messages")
        try:
            frame = json.loads(raw)
            parse_ns += self.perf.clock() - received_ns
            if not isinstance(frame, dict) or not isinstance(frame.get("type"), str):
                raise ValueError("Expected a typed WebSocket message")
            kind = frame["type"]
            if kind in ("subscriptions", "error", "snapshot", "l2update", "heartbeat"):
                started = self.perf.clock()
                self.session.receive(raw, at)
                if kind in ("snapshot", "l2update") and frame.get("product_id") == self.symbol:
                    self.perf.duration("L2 frame processing ms", started)
                    self.latest_receipt_ns = received_ns
                    if kind == "l2update":
                        started = self.perf.clock()
                        exchange = parse_utc(frame["time"])
                        parse_ns += self.perf.clock() - started
                        self.perf.observe("exchange L2 batch to receipt ms", (at - exchange).total_seconds() * 1_000)
            if kind == "subscriptions" and not any(
                row["name"] == "matches" and self.symbol in row["product_ids"] for row in frame["channels"]
            ):
                raise SubscriptionError("Coinbase did not confirm matches")
            if kind in ("match", "last_match", "heartbeat"):
                if not isinstance(frame.get("product_id"), str):
                    raise ValueError("Missing product ID")
                if frame["product_id"] != self.symbol:
                    return
                if kind == "heartbeat":
                    trade_id = frame["last_trade_id"]
                    if type(trade_id) is not int or trade_id < 0:
                        raise ValueError("Invalid heartbeat trade ID")
                    exchange_time = parse_utc(frame["time"])
                    self.heartbeat = trade_id, exchange_time
                    self._anchor_or_target(trade_id, exchange_time, at)
                else:
                    started = self.perf.clock()
                    trade = normalize_trade(self.symbol, frame)
                    parse_ns += self.perf.clock() - started
                    if kind == "last_match":
                        # A subscription's last match is a watermark, not a new execution.
                        self._anchor_or_target(trade.trade_id, trade.timestamp, at)
                    else:
                        self.perf.count("websocket matches")
                        self.perf.observe("exchange trade to receipt ms", (at - trade.timestamp).total_seconds() * 1_000)
                        item = ReceivedTrade(trade, at, receipt_ns=received_ns)
                        try:
                            self._commit(self.sequence.offer(item), at)
                        except OverflowError:
                            # Keep the triggering observation as well as the bounded buffer before retiring it.
                            self.sequence.pending[trade.trade_id] = item
                            self.sequence.target = max(self.sequence.target or trade.trade_id, trade.trade_id)
                            if self.sequence.cursor is None:
                                self._invalidate(at, "Recovery buffer overflow before the first heartbeat")
                                self._verify_from = self.sequence.target
                                self._commit(self.sequence.abandon(self.sequence.target), at)
                            else:
                                self._give_up(at, "Recovery buffer overflow")
                        except ValueError as error:
                            self._invalidate(at, str(error))
                            raise
            self._assess(at)
        except (KeyError, TypeError, ValueError, ExchangeError) as error:
            if isinstance(error, ProtocolError):
                raise
            raise ProtocolError(f"Invalid Coinbase flow message: {error}") from error
        finally:
            self.perf.observe("parse and normalize ms", parse_ns / NS_PER_MS)
            self.perf.observe("pending trades", len(self.sequence.pending))
            if self.sequence.pending:
                oldest = next(iter(self.sequence.pending.values()))
                if oldest.receipt_ns is not None:
                    self.perf.duration("oldest buffered trade age ms", oldest.receipt_ns)

    def sample(self, at, last_price=None, *, slot_at=None):
        if not self.connected or not self.session.ready:
            return BookSample(at, "stale", last_price=last_price, slot_at=slot_at)
        depth = self.settings.heat_depth
        metrics = self.session.book.metrics(depth + 1, 1)
        return BookSample(
            at, "live",
            tuple((row.price, row.quantity) for row in metrics.bids[:depth]),
            tuple((row.price, row.quantity) for row in metrics.asks[:depth]),
            len(metrics.bids) > depth, len(metrics.asks) > depth, self.session.last_update, last_price, slot_at,
        )

    async def _warmup(self):
        start, end = closed_candle_range(self.settings.interval, self.settings.warmup, self.anchor_time)
        return await asyncio.to_thread(self.historical_candles, self.symbol, self.settings.interval,
                                       start=start, end=end, timeout=4)

    def maintain(self, at):
        if self.anchor_time and self.settings.warmup and self._history is None:
            self._history = asyncio.create_task(self._warmup())
        if self._history and self._history.done():
            task, self._history = self._history, False
            try:
                candles = task.result()
                self._event(at, "history", candles=[
                    [row.open_time.isoformat(), *map(str, (row.open, row.high, row.low, row.close, row.volume))]
                    for row in candles
                ])
            except (ValueError, ExchangeError, OSError) as error:
                self._event(at, "recovery", detail=f"Historical warm-up unavailable: {error}")

        if self._recovery and self._recovery[2].done():
            first, last, task = self._recovery
            self._recovery = None
            detail = "REST response did not bridge the gap"
            try:
                for trade in sorted(task.result(), key=lambda row: row.trade_id):
                    if first <= trade.trade_id <= last:
                        self._commit(self.sequence.offer(ReceivedTrade(trade, at, "rest")), at)
            except ValueError as error:
                self._invalidate(at, f"REST trade conflict: {error}")
                self._give_up(at, "Conflicting REST trade data")
            except (ExchangeError, OSError, OverflowError) as error:
                detail = str(error)
            if self.sequence.cursor >= last:
                self._event(at, "recovery", detail=f"Reconciled trade IDs {first}–{last}", first=first, last=last)
                self._attempts = 0
            elif self._attempts >= 2:
                self._give_up(at, detail)
            self._assess(at)

        gap = self.sequence.gap
        if self._recovery is None and gap and self.connected:
            first, last = gap
            if last - first + 1 > self.settings.recovery_limit:
                self._give_up(at, "Gap exceeds the REST recovery limit")
            else:
                self._attempts += 1
                count = min(self.settings.recovery_limit, max(250, (last - first + 1) * 2))
                if self._attempts == 2:
                    count = self.settings.recovery_limit
                task = asyncio.create_task(asyncio.to_thread(self.recent_trades, self.symbol, limit=count, timeout=4))
                self._recovery = first, last, task

    @asynccontextmanager
    async def _watch_pings(self, socket):
        async def measure():
            while True:
                try:
                    async with asyncio.timeout(2):
                        pong = await socket.ping()
                        self.perf.observe("WebSocket ping RTT ms", (await pong) * 1_000)
                except (TimeoutError, WebSocketException):
                    self.perf.count("ping failures")
                await asyncio.sleep(3)

        task = asyncio.create_task(measure())
        try:
            yield
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    async def run(self):
        delay = 1
        try:
            while True:
                self.session = CoinbaseSession(self.symbol)
                self.heartbeat = None
                self._event(datetime.now(UTC), "connection", status="Connecting")
                try:
                    async with connect(URL, open_timeout=8, close_timeout=2, max_queue=32,
                                       max_size=16 * 1024 * 1024) as socket, self._watch_pings(socket):
                        self.connected = True
                        self._event(datetime.now(UTC), "connection", status="Synchronising")
                        async with asyncio.timeout(5):
                            await socket.send(json.dumps({
                                "type": "subscribe", "product_ids": [self.symbol], "channels": list(CHANNELS),
                            }))
                        loop = asyncio.get_running_loop()
                        deadline = loop.time() + 12
                        while True:
                            async with asyncio.timeout_at(deadline):
                                raw = await socket.recv()
                            old_heartbeat = self.session.heartbeats
                            was_ready = self.session.ready
                            self.receive(raw, datetime.now(UTC))
                            if self.session.ready and not was_ready:
                                delay = 1
                                self._event(datetime.now(UTC), "connection", status="Live")
                            if self.session.heartbeats != old_heartbeat:
                                deadline = loop.time() + 6 if self.session.ready else deadline
                            if loop.time() >= deadline:
                                raise TimeoutError("Coinbase snapshot or heartbeat timed out")
                            await asyncio.sleep(0)
                except (OSError, WebSocketException, ProtocolError) as error:
                    now = datetime.now(UTC)
                    self.connected = False
                    self.latest_receipt_ns = None
                    self._event(now, "connection", status="Disconnected", detail=str(error))
                    self._assess(now)
                    if isinstance(error, SubscriptionError):
                        self._set_coverage(now, "uncertain", f"Subscription rejected: {error}")
                        return
                    await asyncio.sleep(delay)
                    delay = min(delay * 2, 30)
        finally:
            self.connected = False
            for task in (self._recovery[2] if self._recovery else None, self._history):
                if task:
                    task.cancel()
                    await asyncio.gather(task, return_exceptions=True)
