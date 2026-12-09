"""Concurrency helpers — worker-count resolution and progress bar.

Shared by ``Stage.map``/``starmap``/``imap_unordered``.
"""
from __future__ import annotations

import os
import sys
import threading
import time
from collections.abc import Callable
from typing import Union

from bioflow.core.logger import get_logger
from bioflow.sdk._result import StageResult

log = get_logger()


_ProgressCallback = Callable[[int, int, StageResult], None]


def _resolve_parallel(parallel: Union[int, str], cpu_per_stage: int) -> int:
    """Translate ``parallel="auto"`` into a concrete worker count.

    ``parallel=N`` (int) is honoured as-is, clamped to ≥ 1.
    ``parallel="auto"`` returns ``max(1, host_cpu // cpu_per_stage)`` so
    the host's logical CPU count is filled without oversubscription.
    """
    if isinstance(parallel, str):
        if parallel.lower() != "auto":
            raise ValueError(
                f"parallel must be int or 'auto', got {parallel!r}"
            )
        host_cpu = os.cpu_count() or 1
        return max(1, host_cpu // max(1, cpu_per_stage))
    return max(1, int(parallel))


class _AnsiProgress:
    """Minimal in-place progress bar — no tqdm dependency.

    ``update(i, n, sr)`` paints
        [###----- ]  4/12  cached=1  fail=0  stage_name
    on a single TTY line.  Falls back to per-completion log lines on
    non-TTY (CI logs, redirected stdout).
    """

    BAR_WIDTH = 28

    def __init__(self, label: str, total: int) -> None:
        self.label = label
        self.total = total
        self.cached = 0
        self.failed = 0
        self.tty = sys.stderr.isatty()
        self.last = -1
        self._lock = threading.Lock()
        self._t0 = time.time()

    def __call__(self, done: int, total: int, sr: StageResult) -> None:
        with self._lock:
            if sr.cached:
                self.cached += 1
            if not sr.ok:
                self.failed += 1
            elapsed = time.time() - self._t0
            rate = done / max(elapsed, 0.01)
            eta = (total - done) / max(rate, 1e-3)
            if self.tty:
                filled = int(self.BAR_WIDTH * done / max(total, 1))
                bar = "#" * filled + "-" * (self.BAR_WIDTH - filled)
                msg = (
                    f"\r  [{bar}] {done:>4d}/{total}  "
                    f"cached={self.cached}  fail={self.failed}  "
                    f"eta={eta:>4.0f}s  {self.label}"
                )
                sys.stderr.write(msg)
                sys.stderr.flush()
                if done == total:
                    sys.stderr.write("\n")
                    sys.stderr.flush()
            else:
                # Non-TTY: emit once every ~5% so logs aren't flooded
                pct = int(100 * done / max(total, 1))
                if pct // 5 != self.last // 5 or done == total:
                    self.last = pct
                    log.info(
                        f"{self.label}: {done}/{total} "
                        f"({pct}%)  cached={self.cached}  fail={self.failed}"
                    )


__all__ = [
    "_AnsiProgress",
    "_ProgressCallback",
    "_resolve_parallel",
]


# Optional public-callback alias kept for backward compatibility with
# anyone importing the old name from bioflow.sdk.
ProgressCallback = _ProgressCallback
