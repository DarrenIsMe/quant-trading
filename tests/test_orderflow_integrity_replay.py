import asyncio
import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from market_data.models import Trade
from orderbook.coinbase import CoinbaseSession, ProtocolError, SubscriptionError
from orderflow.analytics import Analytics
from orderflow.integrity import TradeSequence
from orderflow.live import LiveFeed
from orderflow.models import BookSample, Event, ReceivedTrade, Settings
from orderflow.recording import Recorder, read_events, read_manifest, replay_all
from orderflow.runtime import ReplayPlayer

D = Decimal
BASE = datetime(2025, 1, 1, tzinfo=UTC)


def at(seconds):
    return BASE + timedelta(seconds=seconds)


def received(identifier, *, price="100", symbol="BTC-USD"):
    return ReceivedTrade(Trade(identifier, symbol, at(identifier), D(price), D("0.5"), "buy"), at(identifier + 1))


def frame(kind, identifier, *, price="100", product="BTC-USD", maker_side="sell"):
    return json.dumps({
        "type": kind, "product_id": product, "trade_id": identifier, "last_trade_id": identifier,
        "time": at(identifier).isoformat(), "price": price, "size": "0.5", "side": maker_side,
    })


def test_initial_last_match_only_anchors_and_normalizes_aggressor_side():
    state = Analytics(Settings(warmup=0))
    feed = LiveFeed(state.settings, state.apply)
    feed.connected = True
    feed.receive(frame("last_match", 10), at(11))
    assert state.count == 0 and state.anchor == at(10) and state.session_time == at(10)
    feed.receive(frame("match", 11), at(12))
    feed.receive(frame("match", 11), at(13))
    feed.receive(frame("match", 12, product="ETH-USD"), at(13))
    feed.receive(frame("match", 12, maker_side="buy"), at(14))
    feed.receive(frame("heartbeat", 12), at(15))
    view = state.snapshot("LIVE")
    assert view.coverage == "verified" and view.trades_applied == 2
    assert [item.trade.aggressor_side for item in view.tape] == ["buy", "sell"]
    assert view.tape[0].trade.timestamp == at(11) and view.tape[0].received_at == at(12)
    assert view.cvd == 0 and view.candles[0].volume.total == 1


def test_early_out_of_order_match_buffer_and_conflicting_duplicates():
    window = TradeSequence("BTC-USD", 2)
    assert window.offer(received(12)) == ()
    assert window.anchor(10) == ()
    assert window.gap == (11, 12)
    assert [item.trade.trade_id for item in window.offer(received(11))] == [11, 12]
    assert window.offer(received(11)) == ()
    with pytest.raises(ValueError, match="Conflicting"):
        window.offer(received(11, price="101"))
    with pytest.raises(ValueError, match="another product"):
        window.offer(received(13, symbol="ETH-USD"))
    window.offer(received(15))
    window.offer(received(16))
    with pytest.raises(OverflowError, match="buffer"):
        window.offer(received(17))


def test_acknowledgement_requires_matches_in_addition_to_level2_and_heartbeat():
    feed = LiveFeed(Settings(warmup=0), lambda _: None)
    frame = {"type": "subscriptions", "channels": [
        {"name": channel, "product_ids": ["BTC-USD"]} for channel in ("level2_50", "heartbeat")
    ]}
    with pytest.raises(SubscriptionError, match="matches"):
        feed.receive(json.dumps(frame), at(0))
    with pytest.raises(ProtocolError, match="message"):
        feed.receive("[]", at(0))


def test_heartbeat_gap_recovery_after_reconnect_uses_rest_and_never_duplicates():
    async def check():
        state = Analytics(Settings(warmup=0))
        events = []
        calls = []

        def emit(item):
            events.append(item)
            state.apply(item)

        def rest(symbol, **options):
            calls.append((symbol, options))
            return [received(12).trade, received(11).trade]

        feed = LiveFeed(state.settings, emit, recent_trades=rest)
        feed.connected = True
        feed.receive(frame("last_match", 10), at(10))
        feed.connected = False
        feed._assess(at(11))
        assert feed.sample(at(11)).status == "stale" and state.coverage == "uncertain"

        feed.connected = True
        feed.session = CoinbaseSession(feed.symbol)
        feed.heartbeat = None
        feed.receive(frame("last_match", 12), at(13))
        feed.receive(frame("heartbeat", 12), at(13))
        feed.receive(frame("match", 12), at(13))
        assert state.count == 0
        feed.maintain(at(13))
        await feed._recovery[2]
        feed.maintain(at(14))

        assert calls and calls[0][0] == "BTC-USD"
        assert state.count == 2 and state.coverage == "verified"
        assert [item.source for item in state.tape] == ["rest", "websocket"]
        assert [item.trade.trade_id for item in state.tape] == [11, 12]
        assert any(item.kind == "recovery" for item in events)
        assert state.gap_count == 0 and state.cvd_total == 1

    asyncio.run(check())


def test_exhausted_recovery_invalidates_affected_analytics_and_keeps_later_observations():
    async def check():
        state = Analytics(Settings(warmup=0))
        feed = LiveFeed(state.settings, state.apply, recent_trades=lambda *a, **kw: [])
        feed.connected = True
        feed.receive(frame("last_match", 10), at(10))
        feed.receive(frame("match", 14), at(14))
        for second in (15, 16):
            feed.maintain(at(second))
            await feed._recovery[2]
            feed.maintain(at(second + .25))
        view = state.snapshot("LIVE")
        assert view.gaps == 1 and view.cvd is None
        assert [item.trade.trade_id for item in view.tape] == [14]
        assert view.candles[0].coverage == "incomplete"

    asyncio.run(check())


def test_large_gap_and_recovery_buffer_overflow_are_visible():
    state = Analytics(Settings(warmup=0, recovery_limit=2))
    feed = LiveFeed(state.settings, state.apply)
    feed.connected = True
    feed.receive(frame("last_match", 10), at(10))
    for identifier in (14, 15, 16):
        feed.receive(frame("match", identifier), at(identifier))
    assert feed.sequence.pending == {}
    assert [item.trade.trade_id for item in state.tape] == [14, 15, 16]
    assert state.gap_count == 1 and state.snapshot("LIVE").cvd is None
    assert "buffer overflow" in state.notices[-1][2]

    feed.receive(frame("heartbeat", 25), at(25))
    feed.maintain(at(25))
    assert state.gap_count == 2
    assert "exceeds" in state.notices[-1][2]


def test_recorded_event_order_round_trips_and_replays_deterministically(tmp_path):
    settings = Settings(warmup=0)
    folder = tmp_path / "run"
    recording = Recorder(folder, settings)
    records = [
        Event(at(9), "anchor", {"from": at(9).isoformat()}),
        Event(at(10), "connection", {"status": "Live"}),
        Event(at(11), "trade", received(10).payload()),
        Event(at(11), "trade", received(11).payload()),
        Event(at(11), "book", BookSample(at(11), "live", ((D(99), D(4)),), last_price=D(100)).payload()),
        Event(at(12), "gap", {"from": at(11).isoformat(), "reason": "missing"}),
        Event(at(13), "reset_cvd", {}),
        Event(at(14), "trade", received(12).payload()),
    ]
    for item in records:
        assert recording.append(item)
    recording.close()

    saved, manifest = read_manifest(folder)
    assert saved == settings and manifest["source"] == "LIVE"
    assert manifest["gaps"] == 1 and manifest["events"] == len(records)
    assert list(read_events(folder)) == records
    first, second = replay_all(folder), replay_all(folder)
    assert first == second and first.mode == "REPLAY"
    assert first.trades_applied == 3 and first.cvd == D("0.5") and first.books[-1].last_price == 100


def test_recording_stops_cleanly_at_size_limit_and_rejects_truncated_rows(tmp_path):
    folder = tmp_path / "limited"
    recording = Recorder(folder, Settings(), max_bytes=170)
    item = Event(at(10), "clock", {})
    assert recording.append(item)
    assert recording.append(item)
    assert not recording.append(item) and recording.closed
    assert list(read_events(folder)) == [item, item]
    assert read_manifest(folder)[1]["status"] == "size limit reached"
    with (folder / "events.jsonl").open("ab") as stream:
        stream.write(b'{"n":3')
    with pytest.raises(ValueError, match="truncated"):
        list(read_events(folder))


def test_replay_pause_and_speed_follow_recorded_order():
    rows = [Event(at(i), "clock", {"k": index}) for index, i in enumerate((0, 2, 2, 4))]
    player = ReplayPlayer(rows, speed=2)
    accepted = []
    player.advance(0, accepted.append)
    player.paused = True
    player.advance(10, accepted.append)
    assert accepted == rows[:1]
    player.paused = False
    player.advance(1, accepted.append)
    assert accepted == rows[:3]
    player.advance(1, accepted.append)
    assert accepted == rows and player.status == "Replay finished"
