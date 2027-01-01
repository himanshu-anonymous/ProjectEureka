"""Runtime and memory measurement helpers for Phase 1 OCR benchmarking."""

from __future__ import annotations

import os
import time
import tracemalloc
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Iterator


def _get_rss_bytes() -> int:
    """Read current process Resident Set Size (RSS) in bytes."""
    try:
        import psutil
        return int(psutil.Process(os.getpid()).memory_info().rss)
    except Exception:
        return 0


@dataclass
class ResourceSnapshot:
    """Elapsed wall-clock ms, tracemalloc peak MB, and process RSS delta MB."""

    elapsed_ms: float = 0.0
    peak_tracemalloc_mb: float = 0.0
    rss_before_mb: float = 0.0
    rss_after_mb: float = 0.0
    rss_delta_mb: float = 0.0


@contextmanager
def measure_resources() -> Iterator[ResourceSnapshot]:
    """Context manager measuring wall time, Python allocation peak, and RSS delta."""
    snap = ResourceSnapshot()
    rss_before = _get_rss_bytes()
    started_tracemalloc = not tracemalloc.is_tracing()
    if started_tracemalloc:
        tracemalloc.start()
    else:
        tracemalloc.reset_peak()

    t0 = time.perf_counter()
    try:
        yield snap
    finally:
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        _, peak_bytes = tracemalloc.get_traced_memory()
        if started_tracemalloc:
            tracemalloc.stop()
        rss_after = _get_rss_bytes()

        snap.elapsed_ms = round(elapsed_ms, 2)
        snap.peak_tracemalloc_mb = round(peak_bytes / (1024 * 1024), 3)
        snap.rss_before_mb = round(rss_before / (1024 * 1024), 3)
        snap.rss_after_mb = round(rss_after / (1024 * 1024), 3)
        snap.rss_delta_mb = round((rss_after - rss_before) / (1024 * 1024), 3)
