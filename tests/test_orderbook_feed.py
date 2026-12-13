import asyncio
import json
from datetime import UTC, datetime

import pytest

from orderbook import feed
from orderbook.coinbase import CoinbaseSession, ProtocolError, SubscriptionError

# Synthetic frames use the Coinbase Exchange schema.
NOW = datetime(2025, 1, 1, tzinfo=UTC)
SYMBOL = "BTC-USD"


def ack(product=SYMBOL, channel="level2_50"):
    return {
        "type": "subscriptions",
        "channels": [
            {"name": channel, "product_ids": [product]},
            {"name": "heartbeat", "product_ids": [product]},
        ],
    }


def snapshot(bid="100", ask="101", product=SYMBOL):
    return {
        "type": "snapshot", "product_id": product,
        "bids": [[bid, "2"]], "asks": [[ask, "3"]],
    }


def update(changes, product=SYMBOL):
    return {"type": "l2update", "product_id": product, "time": NOW.isoformat(), "changes": changes}


def heartbeat(sequence=100, product=SYMBOL):
    return {"type": "heartbeat", "product_id": product, "time": NOW.isoformat(), "sequence": sequence}


def deliver(session, *messages):
    for message in messages:
        session.receive(json.dumps(message), NOW)


@pytest.mark.parametrize("channel", ["level2_batch", "level2_50"])
def test_requires_both_acknowledgement_and_snapshot(channel):
    session = CoinbaseSession(SYMBOL)
    assert json.loads(session.subscription()) == {
        "type": "subscribe", "product_ids": [SYMBOL], "channels": ["level2_batch", "heartbeat"],
    }

    deliver(session, snapshot())
    assert not session.ready
    deliver(session, ack(channel=channel))
    assert session.ready
    assert session.last_update == NOW


def test_wrong_symbol_never_mutates_book_or_refreshes_receipt_time():
    session = CoinbaseSession(SYMBOL)
    deliver(session, ack(), snapshot(product="ETH-USD"), heartbeat(product="ETH-USD"))
    assert not session.ready
    assert session.heartbeats == 0
    assert session.last_update is None

    deliver(session, snapshot())
    other_change = update([["buy", "100", "0"]], product="ETH-USD")
    session.receive(json.dumps(other_change), datetime(2025, 1, 2, tzinfo=UTC))
    assert session.updates == 0
    assert session.last_update == NOW
    assert session.book.metrics(1, 1).best_bid == 100


def test_update_and_heartbeats_need_no_consecutive_level2_sequence():
    session = CoinbaseSession(SYMBOL)
    deliver(session, ack(), snapshot(), heartbeat(200))
    deliver(session, update([["sell", "101", "0"], ["sell", "102", "0.1"]]), heartbeat(260))

    assert session.heartbeats == 2
    assert session.updates == 1
    assert session.book.metrics(2, 2).best_ask == 102


def test_update_before_snapshot_is_a_protocol_error():
    session = CoinbaseSession(SYMBOL)
    deliver(session, ack())
    with pytest.raises(ProtocolError, match="before the snapshot"):
        deliver(session, update([["buy", "100", "1"]]))


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("bad JSON", "Invalid WebSocket JSON"),
        ("[]", "with a type"),
        ('{"type":"snapshot"}', "missing a product ID"),
        (json.dumps(update([["buy", "100", "1"], ["sell", "101", "-1"]])), "Quantity"),
        (json.dumps(update([["not-a-side", "101", "1"]])), "Invalid l2update"),
        (json.dumps({"type": "heartbeat", "product_id": SYMBOL, "time": "bad"}), "Invalid heartbeat"),
    ],
)
def test_invalid_frames_fail_without_applying_partial_changes(raw, expected):
    session = CoinbaseSession(SYMBOL)
    deliver(session, ack(), snapshot())
    before = session.book.metrics(2, 2)

    with pytest.raises(ProtocolError, match=expected):
        session.receive(raw, NOW)

    assert session.book.metrics(2, 2) == before
    assert session.updates == 0


def test_wrong_product_acknowledgement_is_rejected():
    with pytest.raises(SubscriptionError, match="not confirmed"):
        deliver(CoinbaseSession(SYMBOL), ack(product="ETH-USD"))


class FakeSocket:
    def __init__(self, *frames):
        self.frames = iter(frames)
        self.sent = []
        self.closed = False

    async def send(self, message):
        self.sent.append(json.loads(message))

    async def recv(self):
        frame = next(self.frames, None)
        if frame is None:
            await asyncio.Future()
        if isinstance(frame, Exception):
            raise frame
        if isinstance(frame, str):
            return frame
        return json.dumps(frame)

    async def close(self):
        self.closed = True


class RecordingMailbox(feed.LatestSnapshot):
    def __init__(self, stop_on):
        super().__init__(SYMBOL)
        self.views = []
        self.reached = asyncio.Event()
        self.stop_on = stop_on

    def publish(self, view):
        super().publish(view)
        self.views.append(view)
        if self.stop_on(view):
            self.reached.set()


def fake_connections(monkeypatch, *sockets):
    connections = iter(sockets)

    async def connect(url, **options):
        assert url == "wss://ws-feed.exchange.coinbase.com"
        assert options["open_timeout"] > 0
        return next(connections)

    monkeypatch.setattr(feed, "connect", connect)


async def run_until(mailbox, **timings):
    task = asyncio.create_task(feed.run_feed(mailbox, **timings))
    try:
        await asyncio.wait_for(mailbox.reached.wait(), timeout=2)
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task


@pytest.mark.parametrize(
    "failure, expected_status", [(OSError("wire closed"), "Disconnected"), ("corrupt frame", "Stale")]
)
def test_reconnect_hides_old_levels_and_waits_for_a_new_snapshot(monkeypatch, failure, expected_status):
    first = FakeSocket(ack(), snapshot(), failure)
    second = FakeSocket(ack(), heartbeat(), snapshot(bid="95", ask="97"))
    fake_connections(monkeypatch, first, second)
    monkeypatch.setattr(feed, "RECONNECT_INITIAL", 0)

    async def scenario():
        mailbox = RecordingMailbox(lambda view: view.metrics is not None and view.metrics.best_bid == 95)
        await run_until(mailbox)

        assert [view.status for view in mailbox.views] == [
            "Synchronising", "Live", expected_status, "Synchronising", "Live", "Stopped",
        ]
        assert mailbox.views[1].metrics.best_bid == 100
        assert all(view.metrics is None for view in mailbox.views[2:4])
        assert mailbox.views[2].last_update is not None
        assert mailbox.views[2].connected_at is None
        assert mailbox.views[3].connected_at is not None
        assert mailbox.views[3].messages_received == 0
        assert mailbox.views[4].messages_received == 3
        assert mailbox.views[4].metrics.best_ask == 97
        assert len(mailbox.views[4].metrics.bids) == 1

    asyncio.run(scenario())
    assert first.closed and second.closed
    assert first.sent == second.sent


@pytest.mark.parametrize(
    "frames, expected_status, message",
    [
        ((ack(),), "Disconnected", "initial snapshot timed out"),
        ((ack(), snapshot(), heartbeat(product="ETH-USD")), "Stale", "heartbeat timed out"),
    ],
)
def test_timeouts_invalidate_the_book(monkeypatch, frames, expected_status, message):
    socket = FakeSocket(*frames)
    fake_connections(monkeypatch, socket)

    async def scenario():
        mailbox = RecordingMailbox(lambda view: view.status == expected_status)
        await run_until(mailbox, sync_timeout=0.15, heartbeat_timeout=0.15)
        failed = next(view for view in mailbox.views if view.status == expected_status)
        assert message in failed.detail
        assert failed.metrics is None

    asyncio.run(scenario())
    assert socket.closed


def test_subscription_rejection_reports_reason_and_closes(monkeypatch):
    socket = FakeSocket({"type": "error", "message": "Unknown product"})
    fake_connections(monkeypatch, socket)

    async def scenario():
        mailbox = feed.LatestSnapshot(SYMBOL)
        await feed.run_feed(mailbox)
        assert mailbox.read().status == "Unavailable"
        assert "Subscription rejected: Unknown product" == mailbox.read().detail

    asyncio.run(scenario())
    assert socket.closed


def test_refresh_coalesces_display_views_without_dropping_updates(monkeypatch):
    socket = FakeSocket(
        ack(), snapshot(), update([["buy", "99", "5"]]), update([["buy", "100", "0"]]),
        update([["sell", "101", "7"]]), heartbeat(), {"type": "ignored"},
    )
    fake_connections(monkeypatch, socket)

    async def scenario():
        mailbox = RecordingMailbox(lambda view: view.updates == 3)
        await run_until(mailbox, refresh=0.1)

        live = [view for view in mailbox.views if view.metrics is not None]
        assert [view.updates for view in live] == [0, 3]
        assert [view.messages_received for view in live] == [2, 7]
        assert live[-1].connected_at == live[0].connected_at
        assert live[-1].metrics.best_bid == 99
        assert live[-1].metrics.bid_liquidity == 5
        assert live[-1].metrics.ask_liquidity == 7

    asyncio.run(scenario())
