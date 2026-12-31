"""Protections of the hosted version (``--accounts``): request sizes and sign-in attempts."""

from __future__ import annotations

import threading
import time
from collections import deque

MB = 1024 * 1024
# largest request body by path; a posted ride of 24 h is about 25 MB
BODY_LIMITS = {
    "/api/rides": 40 * MB,
    "/api/routes/import": 10 * MB,
    "/api/workouts/import": 1 * MB,
}
DEFAULT_BODY_LIMIT = 64 * 1024

WINDOW_S = 15 * 60
MAX_PER_NAME_AND_ADDRESS = 8
MAX_PER_ADDRESS = 30
MAX_PER_NAME = 100  # guessing from many addresses; high, so it cannot easily lock a user out
MAX_KEYS = 10_000


def body_limit(path: str) -> int:
    return BODY_LIMITS.get(path, DEFAULT_BODY_LIMIT)


class FailedLogins:
    """Failed sign-ins of the last quarter of an hour, in memory."""

    def __init__(self):
        self._failures: dict[tuple, deque[float]] = {}
        self._lock = threading.Lock()

    def _keys(self, name: str, address: str) -> tuple[tuple[tuple, int], ...]:
        name = name.casefold()
        return (
            (("pair", name, address), MAX_PER_NAME_AND_ADDRESS),
            (("address", address), MAX_PER_ADDRESS),
            (("name", name), MAX_PER_NAME),
        )

    def _recent(self, key: tuple, now: float) -> deque[float]:
        times = self._failures.get(key)
        if times is None:
            return deque()
        while times and times[0] <= now - WINDOW_S:
            times.popleft()
        if not times:
            del self._failures[key]
        return times

    def attempt(self, name: str, address: str, now: float | None = None) -> bool:
        """Whether a password may be tried, counting it as failed until ``succeeded``:
        counted before the (slow) check, so that a burst cannot get past the limit."""
        now = time.monotonic() if now is None else now
        with self._lock:
            keys = self._keys(name, address)
            if any(len(self._recent(k, now)) >= most for k, most in keys):
                return False
            if len(self._failures) > MAX_KEYS:  # made-up names: forget the oldest
                for key in list(self._failures)[: MAX_KEYS // 2]:
                    del self._failures[key]
            for key, _ in keys:
                self._failures.setdefault(key, deque()).append(now)
            return True

    def succeeded(self, name: str, address: str) -> None:
        """The last attempt was right: it does not count."""
        with self._lock:
            for key, _ in self._keys(name, address):
                if times := self._failures.get(key):
                    times.pop()
