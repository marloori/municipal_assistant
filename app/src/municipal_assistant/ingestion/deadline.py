"""A time limit for processing one upload (security baseline, technical documentation §5).

Python cannot stop a running thread, so the limit is cooperative. The pipeline calls
`Deadline.check` between units of work: before each page of the audit, where OCR takes
most of the time, and before embedding and indexing. One slow page therefore always
finishes, and the limit can be exceeded by at most the time of that page. Rendering
size and the OCR engine's `max_side_len` bound it.

The checks run before anything is written to the index, so a document that runs out of
time leaves nothing behind.
"""

import time
from collections.abc import Callable


class DeadlineExceeded(Exception):
    """The time allowed for one upload ran out; `stage` says where it was noticed."""

    def __init__(self, stage: str, limit_s: float) -> None:
        super().__init__(f"Time limit of {limit_s:g} s exceeded at {stage}.")
        self.stage = stage
        self.limit_s = limit_s


class Deadline:
    """A point in time after which work must stop.

    Args:
        limit_s: Seconds allowed from creation. None means no limit (corpus audit and
            evaluation tools, which run offline on known files).
        clock: Monotonic clock in seconds; tests pass a fake one. The default is
            `time.perf_counter`, monotonic too: `time.monotonic` ticks only every
            15.6 ms on Windows.
    """

    def __init__(
        self, limit_s: float | None, clock: Callable[[], float] = time.perf_counter
    ) -> None:
        if limit_s is not None and limit_s <= 0:
            raise ValueError("limit_s must be positive or None")
        self.limit_s = limit_s
        self._clock = clock
        self._end = None if limit_s is None else clock() + limit_s

    def remaining_s(self) -> float | None:
        """Seconds left (never negative), or None without a limit."""
        if self._end is None:
            return None
        return max(0.0, self._end - self._clock())

    def check(self, stage: str) -> None:
        """Raise DeadlineExceeded if the time is up; `stage` names the next unit of work."""
        if self._end is not None and self._clock() >= self._end:
            raise DeadlineExceeded(stage, self.limit_s or 0.0)
