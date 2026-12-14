"""Bounded local market event recording and deterministic replay input."""

import json
import re
from datetime import UTC, datetime
from pathlib import Path

from market_data.models import parse_utc

from orderflow.analytics import Analytics
from orderflow.models import Event, Settings

RECORDINGS = Path("data/orderflow")
VERSION = 1
MAX_RECORD_BYTES = 100 * 1024 * 1024
MAX_LINE_BYTES = 1024 * 1024


def recording_path(name: str) -> Path:
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", name):
        raise ValueError("Recording name must use letters, digits, dashes or underscores")
    return RECORDINGS / name


class Recorder:
    """Write stable record order and stop at the limit without discarding the prefix."""

    def __init__(self, path, settings: Settings, *, max_bytes=MAX_RECORD_BYTES):
        if type(max_bytes) is not int or max_bytes <= 0:
            raise ValueError("Recording byte limit must be positive")
        self.path = Path(path)
        self.path.mkdir(parents=True, exist_ok=False)
        self.limit = max_bytes
        self.metadata = {
            "schema": VERSION, "source": "LIVE", "venue": "Coinbase Exchange",
            "config": settings.metadata(), "opened_utc": datetime.now(UTC).isoformat(),
            "status": "recording", "events": 0, "bytes": 0, "gaps": 0,
            "coverage": "uncertain", "limitations": "Trade coverage is local to this recording. L2 is sampled.",
        }
        self._file = (self.path / "events.jsonl").open("xb")
        try:
            self._write_metadata()
        except OSError:
            self._file.close()
            raise

    @property
    def closed(self):
        return self._file.closed

    def _write_metadata(self):
        pending = self.path / "manifest.tmp"
        pending.write_text(json.dumps(self.metadata, indent=2) + "\n", encoding="utf-8")
        pending.replace(self.path / "manifest.json")

    def append(self, event: Event) -> bool:
        if self.closed:
            return False
        row = {"n": self.metadata["events"] + 1, "at": event.at.isoformat(), "kind": event.kind, "data": event.data}
        wire = (json.dumps(row, separators=(",", ":"), allow_nan=False) + "\n").encode("utf-8")
        if len(wire) > MAX_LINE_BYTES or self.metadata["bytes"] + len(wire) > self.limit:
            self.close("size limit reached")
            return False
        self._file.write(wire)
        self.metadata["events"] += 1
        self.metadata["bytes"] += len(wire)
        if event.kind == "gap":
            self.metadata["gaps"] += 1
            self.metadata["coverage"] = "incomplete"
        elif event.kind == "coverage":
            self.metadata["coverage"] = event.data["status"]
        return True

    def close(self, reason="stopped"):
        if not self.closed:
            self._file.close()
            self.metadata["status"] = reason
            self.metadata["closed_utc"] = datetime.now(UTC).isoformat()
            self._write_metadata()


def read_manifest(path) -> tuple[Settings, dict]:
    manifest = json.loads((Path(path) / "manifest.json").read_text(encoding="utf-8"))
    if manifest.get("schema") != VERSION or manifest.get("source") != "LIVE":
        raise ValueError("Expected a version 1 live Coinbase recording")
    return Settings.from_metadata(manifest["config"]), manifest


def read_events(path):
    """Yield complete events in recording sequence, even when exchange times tie."""
    with (Path(path) / "events.jsonl").open("rb") as stream:
        expected = 1
        while line := stream.readline(MAX_LINE_BYTES + 1):
            if len(line) > MAX_LINE_BYTES or not line.endswith(b"\n"):
                raise ValueError(f"Recording event {expected} is oversized or truncated")
            try:
                row = json.loads(line)
                if row["n"] != expected or not isinstance(row["data"], dict):
                    raise ValueError("Missing sequence or payload")
                yield Event(parse_utc(row["at"]), row["kind"], row["data"])
            except (KeyError, TypeError, ValueError) as error:
                raise ValueError(f"Invalid recording event {expected}: {error}") from error
            expected += 1


def replay_all(path):
    """Offline analytical replay used by tests and headless inspection."""
    settings, _ = read_manifest(path)
    analytics = Analytics(settings)
    for event in read_events(path):
        analytics.apply(event)
    return analytics.snapshot("REPLAY")
