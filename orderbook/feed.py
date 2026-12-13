"""Read WebSocket messages in order and publish bounded display views."""

import asyncio
from dataclasses import dataclass
from datetime import UTC, datetime
from threading import Lock
from time import monotonic

from websockets.asyncio.client import connect
from websockets.exceptions import WebSocketException

from orderbook.book import BookMetrics
from orderbook.coinbase import URL, CoinbaseSession, ProtocolError, SubscriptionError

RECONNECT_INITIAL = 1.0
RECONNECT_MAX = 30.0


@dataclass(frozen=True)
class DisplaySnapshot:
    symbol: str
    status: str
    detail: str = ""
    last_update: datetime | None = None
    metrics: BookMetrics | None = None
    updates: int = 0
    heartbeats: int = 0
    connected_at: float | None = None
    messages_received: int = 0


class LatestSnapshot:
    """A single slot shared by the async feed and the GUI thread."""

    def __init__(self, symbol: str) -> None:
        self._lock = Lock()
        self._snapshot = DisplaySnapshot(symbol, "Connecting", "Opening the Coinbase feed")

    def publish(self, snapshot: DisplaySnapshot) -> None:
        with self._lock:
            self._snapshot = snapshot

    def read(self) -> DisplaySnapshot:
        with self._lock:
            return self._snapshot


async def _consume(
    socket, session, mailbox, connected_at, *, levels, imbalance_levels, refresh, sync_timeout,
    heartbeat_timeout,
) -> None:
    loop = asyncio.get_running_loop()
    health_deadline = loop.time() + sync_timeout
    async with asyncio.timeout_at(health_deadline):
        await socket.send(session.subscription())

    next_publish = loop.time() + refresh
    messages_received = published_messages = 0
    previous_view = mailbox.read()
    book_revision = (0, 0)
    metrics = None
    while True:
        now = loop.time()
        if now >= health_deadline:
            if session.ready:
                raise TimeoutError("Coinbase heartbeat timed out")
            raise TimeoutError("Subscription acknowledgement or initial snapshot timed out")

        wake_at = health_deadline
        if messages_received != published_messages:
            if now >= next_publish or (session.ready and metrics is None):
                revision = (session.snapshots, session.updates)
                if session.ready and revision != book_revision:
                    metrics = session.book.metrics(levels, imbalance_levels)
                    book_revision = revision
                mailbox.publish(DisplaySnapshot(
                    symbol=session.symbol,
                    status="Live" if session.ready else previous_view.status,
                    detail="Coinbase Exchange Level 2 batch" if session.ready else previous_view.detail,
                    last_update=session.last_update if session.ready else previous_view.last_update,
                    metrics=metrics,
                    updates=session.updates,
                    heartbeats=session.heartbeats,
                    connected_at=connected_at,
                    messages_received=messages_received,
                ))
                published_messages = messages_received
                next_publish = now + refresh
            else:
                wake_at = min(wake_at, next_publish)

        try:
            # Cancelling websockets.recv() at the refresh deadline preserves the next frame.
            async with asyncio.timeout_at(wake_at):
                raw = await socket.recv()
        except TimeoutError:
            continue

        messages_received += 1
        was_ready = session.ready
        heartbeats = session.heartbeats
        session.receive(raw, datetime.now(UTC))
        if session.ready and (not was_ready or session.heartbeats != heartbeats):
            health_deadline = loop.time() + heartbeat_timeout
        # Give socket maintenance and shutdown a turn if messages are already buffered.
        await asyncio.sleep(0)


async def run_feed(
    mailbox: LatestSnapshot,
    *,
    levels: int = 12,
    imbalance_levels: int = 10,
    refresh: float = 0.25,
    connect_timeout: float = 10,
    sync_timeout: float = 12,
    heartbeat_timeout: float = 6,
) -> None:
    """Reconnect recoverable failures with a new book for each connection."""
    symbol = mailbox.read().symbol
    delay = RECONNECT_INITIAL
    try:
        while True:
            session = CoinbaseSession(symbol)
            socket = None
            try:
                socket = await connect(
                    URL, open_timeout=connect_timeout, close_timeout=2,
                    ping_interval=20, ping_timeout=10, max_size=16 * 1024 * 1024, max_queue=32,
                )
                connected_at = monotonic()
                mailbox.publish(DisplaySnapshot(
                    symbol, "Synchronising", "Waiting for subscription and snapshot",
                    mailbox.read().last_update, connected_at=connected_at,
                ))
                await _consume(
                    socket, session, mailbox, connected_at, levels=levels, imbalance_levels=imbalance_levels,
                    refresh=refresh, sync_timeout=sync_timeout, heartbeat_timeout=heartbeat_timeout,
                )
            except (OSError, WebSocketException, ProtocolError) as error:
                last_update = session.last_update if session.ready else mailbox.read().last_update
                if isinstance(error, SubscriptionError):
                    status = "Stale" if last_update is not None else "Unavailable"
                    mailbox.publish(DisplaySnapshot(
                        symbol, status, f"Subscription rejected: {error}", last_update
                    ))
                    return
                invalid_book = socket is not None and isinstance(error, (ProtocolError, TimeoutError))
                status = "Stale" if invalid_book and last_update is not None else "Disconnected"
                if session.ready:
                    delay = RECONNECT_INITIAL
                reason = str(error) or type(error).__name__
                mailbox.publish(DisplaySnapshot(
                    symbol, status, f"{reason}. Retrying in {delay:g}s", last_update
                ))
            finally:
                if socket is not None:
                    await socket.close()

            await asyncio.sleep(delay)
            delay = min(delay * 2, RECONNECT_MAX)
    except asyncio.CancelledError:
        mailbox.publish(DisplaySnapshot(
            symbol, "Stopped", "Feed closed", mailbox.read().last_update
        ))
        raise
