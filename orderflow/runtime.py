"""One writer owns the market state and publishes bounded display snapshots."""

import asyncio
from contextlib import suppress
from datetime import UTC, datetime
from math import isfinite
from queue import Empty, Full, Queue
from threading import Event as StopFlag, Lock, Thread
from time import process_time

from orderflow.analytics import Analytics
from orderflow.live import LiveFeed
from orderflow.models import Event
from orderflow.performance import Performance, resident_memory_reader
from orderflow.sampling import SampleSchedule
from orderflow.recording import MAX_RECORD_BYTES, Recorder, read_events, read_manifest, recording_path


class ReplayPlayer:
    def __init__(self, events, speed=1.0):
        self.events = iter(events)
        self.current = next(self.events, None)
        self.origin = self.current.at if self.current else None
        self.seconds = 0.0
        self.speed = speed
        self.paused = False

    def advance(self, elapsed, emit):
        if self.paused or self.current is None:
            return
        self.seconds += elapsed * self.speed
        # Bound work per refresh without advancing past any unprocessed event.
        for _ in range(500):
            if self.current is None or (self.current.at - self.origin).total_seconds() > self.seconds:
                return
            emit(self.current)
            self.current = next(self.events, None)

    @property
    def status(self):
        if self.current is None:
            return "Replay finished"
        return f"{'Paused' if self.paused else 'Playing'} at {self.speed:g}×"


class Workstation:
    def __init__(self, settings, *, replay=None, speed=1, record=None, record_max_bytes=MAX_RECORD_BYTES):
        self.manifest = None
        if replay is not None:
            settings, self.manifest = read_manifest(replay)
        self.settings = settings
        self.mode = "LIVE" if replay is None else "REPLAY"
        self.analytics = Analytics(settings)
        self.recorder = None
        self.recording = "Recording off"
        self.initial_record = record
        self.record_max_bytes = record_max_bytes
        self.player = ReplayPlayer(read_events(replay), speed) if replay is not None else None
        self.perf = Performance()
        self.feed = LiveFeed(settings, self.apply, performance=self.perf) if self.player is None else None
        self._timing = (None, None, None)
        self._sample_receipt_ns = None
        self._cpu_sample = self.perf.clock(), process_time()
        self._memory = resident_memory_reader()
        self._lock = Lock()
        self._snapshot = self.analytics.snapshot(self.mode)
        self.commands = Queue(maxsize=32)
        self.stop = StopFlag()
        self.worker = None

    def read(self):
        with self._lock:
            return self._snapshot

    def read_display(self):
        with self._lock:
            return self._snapshot, self._timing

    def publish(self):
        started = self.perf.clock()
        playback = self.player.status if self.player is not None else ""
        snapshot = self.analytics.snapshot(self.mode, recording=self.recording, playback=playback)
        with self._lock:
            published = self.perf.clock()
            self._snapshot = snapshot
            trade_receipt = self.feed.trade_receipt_ns if self.feed else None
            self._timing = published, trade_receipt, self._sample_receipt_ns
        self.perf.duration("snapshot publication ms", started, published)
        self.perf.observe("control queue depth", self.commands.qsize())
        ns, cpu = self._cpu_sample
        current = process_time()
        if published > ns:
            self.perf.observe("process CPU % of one core", (current - cpu) * 1e11 / (published - ns))
        self._cpu_sample = published, current
        memory = self._memory()
        if memory is not None:
            self.perf.observe("process working set MiB", memory)

    def apply(self, event):
        started = self.perf.clock()
        self.analytics.apply(event)
        if event.kind == "trade":
            self.perf.duration("trade analytics ms", started)
        if self.recorder is not None:
            try:
                if not self.recorder.append(event):
                    self.recording = f"Recording stopped: {self.recorder.metadata['status']}"
                    self.recorder = None
            except OSError as error:
                self.recording = f"Recording stopped: {error}"
                with suppress(OSError):
                    self.recorder.close("write failure")
                self.recorder = None

    def send(self, name, value=None):
        try:
            self.commands.put_nowait((name, value))
        except Full:
            return False
        return True

    def start(self):
        def body():
            try:
                asyncio.run(self.run())
            except Exception as error:
                self.analytics.connection = "Error"
                self.analytics.coverage = "uncertain"
                self.analytics.detail = str(error)
                self.publish()
        self.worker = Thread(target=body, name="Order flow worker", daemon=True)
        self.worker.start()

    def _start_recording(self, name, now):
        if self.player is not None or self.recorder is not None:
            raise ValueError("Recording can only start once on a live session")
        self.recorder = Recorder(recording_path(name), self.settings, max_bytes=self.record_max_bytes)
        self.recording = f"Recording · {name}"
        if self.analytics.anchor:
            # A midstream recording intentionally starts its own coverage and CVD history.
            self.recorder.append(Event(now, "anchor", {"from": now.isoformat()}))
            self.recorder.append(Event(now, "connection", {"status": self.analytics.connection}))

    def _stop_recording(self):
        if self.recorder:
            self.recorder.close()
            self.recorder = None
        self.recording = "Recording off"

    def _commands(self, at):
        while True:
            try:
                name, value = self.commands.get_nowait()
            except Empty:
                return
            try:
                if name == "record":
                    self._start_recording(value, at)
                elif name == "stop_recording":
                    self._stop_recording()
                elif name == "reset_cvd" and self.feed is not None:
                    self.apply(Event(at, "reset_cvd", {}))
                elif name == "pause" and self.player is not None:
                    self.player.paused = bool(value)
                elif name == "speed" and self.player is not None:
                    speed = float(value)
                    if not isfinite(speed) or not .1 <= speed <= 100:
                        raise ValueError("Replay speed must be between 0.1 and 100")
                    self.player.speed = speed
            except (ValueError, OSError) as error:
                self.recording = str(error)

    async def run(self):
        loop = asyncio.get_running_loop()
        task = None
        try:
            if self.feed is not None:
                if self.initial_record:
                    self._start_recording(self.initial_record, datetime.now(UTC))
                task = asyncio.create_task(self.feed.run())
            last = next_publish = loop.time()
            schedule = SampleSchedule(datetime.now(UTC), last, self.settings.heat_seconds)
            while not self.stop.is_set():
                at = datetime.now(UTC)
                now = loop.time()
                self._commands(at)
                if self.feed is not None:
                    if task.done():
                        task.result()
                    self.feed.maintain(at)
                    due = schedule.take(now)
                    if due is not None:
                        slot, skipped, delay_ms = due
                        self.perf.observe("sample scheduling delay ms", delay_ms)
                        self.perf.count("missed sample slots", skipped)
                        last_price = self.analytics.last_trade
                        started = self.perf.clock()
                        sample = self.feed.sample(at, last_price.trade.price if last_price else None, slot_at=slot)
                        self.perf.duration("L2 sample build ms", started)
                        self._sample_receipt_ns = self.feed.latest_receipt_ns if sample.status == "live" else None
                        self.perf.count(f"{sample.status} book samples")
                        self.apply(Event(at, "book", sample.payload()))
                else:
                    self.player.advance(now - last, self.apply)
                if now >= next_publish:
                    self.publish()
                    next_publish = now + .5
                last = now
                await asyncio.sleep(.04)
        finally:
            try:
                if task is not None:
                    task.cancel()
                    with suppress(asyncio.CancelledError):
                        await task
            finally:
                if self.recorder is not None:
                    self.apply(Event(datetime.now(UTC), "connection", {"status": "Stopped"}))
                    self._stop_recording()
                self.publish()
