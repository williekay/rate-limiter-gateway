"""The two algorithms. Both take an injectable clock so tests never sleep.

Token bucket: allows bursts up to capacity, refills steadily. Good for
"average rate with some burst".
Sliding window: counts requests in the trailing window. Good for a hard
"at most N in any rolling minute" guarantee, no fixed-window edge burst.
"""
from __future__ import annotations
import time
from collections import deque

class TokenBucket:
    def __init__(self, capacity, refill_per_second, clock=time.monotonic):
        if capacity <= 0 or refill_per_second <= 0:
            raise ValueError("capacity and refill rate must be positive")
        self.capacity = float(capacity)
        self.refill = float(refill_per_second)
        self._clock = clock
        self._tokens = float(capacity)
        self._updated = clock()

    def _refill_now(self):
        now = self._clock()
        self._tokens = min(self.capacity,
                           self._tokens + (now - self._updated) * self.refill)
        self._updated = now
        return now

    def try_acquire(self, cost=1.0):
        """Return (allowed, remaining_tokens, retry_after_seconds)."""
        self._refill_now()
        if self._tokens >= cost:
            self._tokens -= cost
            return True, self._tokens, 0.0
        retry = (cost - self._tokens) / self.refill
        return False, self._tokens, retry

    @property
    def tokens(self):
        self._refill_now()
        return self._tokens

class SlidingWindow:
    def __init__(self, limit, window_seconds, clock=time.monotonic):
        if limit <= 0 or window_seconds <= 0:
            raise ValueError("limit and window must be positive")
        self.limit = int(limit)
        self.window = float(window_seconds)
        self._clock = clock
        self._hits = deque()

    def _prune(self, now):
        cutoff = now - self.window
        while self._hits and self._hits[0] <= cutoff:
            self._hits.popleft()

    def try_acquire(self):
        """Return (allowed, remaining_in_window, retry_after_seconds)."""
        now = self._clock()
        self._prune(now)
        if len(self._hits) < self.limit:
            self._hits.append(now)
            return True, self.limit - len(self._hits), 0.0
        retry = self._hits[0] + self.window - now
        return False, 0, max(retry, 0.0)

    @property
    def current_count(self):
        self._prune(self._clock())
        return len(self._hits)
