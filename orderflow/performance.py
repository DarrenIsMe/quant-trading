"""Bounded measurements shared by the feed, snapshot publisher, and renderer."""

from collections import defaultdict, deque
from dataclasses import dataclass
from math import ceil, isfinite
from threading import Lock
from time import perf_counter_ns
import sys

NS_PER_MS = 1_000_000
NS_PER_SECOND = 1_000_000_000


@dataclass(frozen=True)
class Distribution:
    count: int
    p50: float
    p95: float
    p99: float
    maximum: float


def distribution(samples) -> Distribution | None:
    ordered = sorted(samples)
    if not ordered:
        return None
    n = len(ordered)
    return Distribution(n, ordered[ceil(n * .50) - 1], ordered[ceil(n * .95) - 1],
                        ordered[ceil(n * .99) - 1], ordered[-1])


class Performance:
    """Most recent samples per metric, and fixed-size rate buckets."""

    def __init__(self, *, capacity=4096, rate_seconds=10, clock=perf_counter_ns):
        self.clock = clock
        self._start = clock()
        self._samples = defaultdict(lambda: deque(maxlen=capacity))
        self._rates = defaultdict(dict)
        self._totals = defaultdict(int)
        self._last = {}
        self._rate_seconds = rate_seconds
        self._lock = Lock()

    def observe(self, field, value):
        if isfinite(value):
            with self._lock:
                self._samples[field].append(value)

    def duration(self, field, start_ns, end_ns=None):
        end_ns = self.clock() if end_ns is None else end_ns
        self.observe(field, (end_ns - start_ns) / NS_PER_MS)

    def count(self, field, amount=1):
        second = (self.clock() - self._start) // NS_PER_SECOND
        with self._lock:
            slots = self._rates[field]
            slots[second] = slots.get(second, 0) + amount
            self._totals[field] += amount
            for expired in tuple(slots):
                if expired <= second - self._rate_seconds:
                    del slots[expired]

    def display(self, publication_ns, receipt_ns, rendered_ns):
        if publication_ns is None:
            return
        with self._lock:
            if publication_ns <= self._last.get("display", -1):
                return
            self._last["display"] = publication_ns
            self._samples["publication to display ms"].append((rendered_ns - publication_ns) / NS_PER_MS)
            if receipt_ns is not None and receipt_ns > self._last.get("receipt", -1):
                self._last["receipt"] = receipt_ns
                self._samples["receipt to display ms"].append((rendered_ns - receipt_ns) / NS_PER_MS)
        self.count("displayed snapshots")

    def summary(self):
        elapsed = (self.clock() - self._start) / NS_PER_SECOND
        cutoff = int(elapsed) - self._rate_seconds + 1
        with self._lock:
            data = {name: tuple(values) for name, values in self._samples.items()}
            rates = {name: sum(value for epoch, value in slots.items() if epoch >= cutoff)
                     for name, slots in self._rates.items()}
            totals = dict(self._totals)
        return {
            "seconds": elapsed,
            "metrics": {name: distribution(values) for name, values in data.items()},
            "rates": {name: value / max(.001, min(elapsed, self._rate_seconds)) for name, value in rates.items()},
            "counts": totals,
        }


def resident_memory_reader():
    """Return a best-effort process working-set reader in MiB on Windows."""
    if sys.platform != "win32":
        return lambda: None

    import ctypes
    from ctypes import wintypes

    class MemoryCounters(ctypes.Structure):
        _fields_ = [
            ("size", wintypes.DWORD), ("page_fault_count", wintypes.DWORD),
            ("peak_working_set", ctypes.c_size_t), ("working_set", ctypes.c_size_t),
            ("peak_paged_pool", ctypes.c_size_t), ("paged_pool", ctypes.c_size_t),
            ("peak_nonpaged_pool", ctypes.c_size_t), ("nonpaged_pool", ctypes.c_size_t),
            ("pagefile", ctypes.c_size_t), ("peak_pagefile", ctypes.c_size_t),
        ]

    kernel = ctypes.WinDLL("kernel32")
    kernel.GetCurrentProcess.restype = wintypes.HANDLE
    handle = kernel.GetCurrentProcess()
    get_memory = kernel.K32GetProcessMemoryInfo
    get_memory.argtypes = [wintypes.HANDLE, ctypes.POINTER(MemoryCounters), wintypes.DWORD]
    get_memory.restype = wintypes.BOOL
    info = MemoryCounters()

    def read():
        size = ctypes.sizeof(info)
        if get_memory(handle, ctypes.byref(info), size):
            return info.working_set / (1024 ** 2)
        return None

    return read
