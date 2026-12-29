"""The two algorithms. Both take an injectable clock so tests never sleep.

Token bucket: allows bursts up to capacity, refills steadily. Good for
"average rate with some burst".
Sliding window: counts requests in the trailing window. Good for a hard
"at most N in any rolling minute" guarantee, no fixed-window edge burst.

Both expose peek()/record() in addition to try_acquire(). The gateway peeks
at both limiters before recording in either, so a request denied by one
limiter does not consume allowance in the other.
"""
from __future__ import annotations

import time
from collections import deque

from .errors import ValidationError


def _check_cost(cost, whole=False):
    if not isinstance(cost, (int, float)) or isinstance(cost, bool) or cost <= 0:
        raise ValidationError("cost must be a positive number")
    if whole and int(cost) != cost:
        raise ValidationError("sliding-window cost must be a whole number")


class TokenBucket:
    def __init__(self, capacity, refill_per_second, clock=time.monotonic):
        if capacity <= 0 or refill_per_second <= 0:
            raise ValidationError("capacity and refill rate must be positive")
        self.capacity = float(capacity)
        self.refill = float(refill_per_second)
        self._clock = clock
        self._tokens = float(capacity)
        self._updated = clock()

    def _refill_now(self):
        now = self._clock()
        self._tokens = min(
            self.capacity, self._tokens + (now - self._updated) * self.refill
        )
        self._updated = now
        return now

    def peek(self, cost=1.0):
        """Return (would_allow, tokens_available, retry_after) without spending."""
        _check_cost(cost)
        self._refill_now()
        if self._tokens >= cost:
            return True, self._tokens, 0.0
        return False, self._tokens, (cost - self._tokens) / self.refill

    def record(self, cost=1.0):
        _check_cost(cost)
        self._refill_now()
        self._tokens -= cost
        return self._tokens

    def try_acquire(self, cost=1.0):
        """Return (allowed, remaining_tokens, retry_after_seconds)."""
        allowed, _tokens, retry = self.peek(cost)
        if allowed:
            return True, self.record(cost), 0.0
        return False, self._tokens, retry

    @property
    def tokens(self):
        self._refill_now()
        return self._tokens

    def reset(self):
        self._tokens = self.capacity
        self._updated = self._clock()


class SlidingWindow:
    def __init__(self, limit, window_seconds, clock=time.monotonic):
        if limit <= 0 or window_seconds <= 0:
            raise ValidationError("limit and window must be positive")
        self.limit = int(limit)
        self.window = float(window_seconds)
        self._clock = clock
        self._hits = deque()

    def _prune(self, now):
        cutoff = now - self.window
        while self._hits and self._hits[0] <= cutoff:
            self._hits.popleft()

    def peek(self, cost=1):
        """Return (would_allow, remaining_after, retry_after) without recording.

        A weighted request counts as `cost` hits in the window.
        """
        _check_cost(cost, whole=True)
        cost = int(cost)
        now = self._clock()
        self._prune(now)
        if len(self._hits) + cost <= self.limit:
            return True, self.limit - len(self._hits) - cost, 0.0
        if self._hits:
            expire_index = len(self._hits) + cost - self.limit - 1
            expire_index = min(expire_index, len(self._hits) - 1)
            retry = self._hits[expire_index] + self.window - now
        else:
            retry = self.window
        return False, 0, max(retry, 0.0)

    def record(self, cost=1):
        cost = int(cost)
        now = self._clock()
        self._prune(now)
        self._hits.extend([now] * cost)
        return self.limit - len(self._hits)

    def try_acquire(self, cost=1):
        allowed, remaining, retry = self.peek(cost)
        if allowed:
            return True, self.record(cost), 0.0
        return False, 0, retry

    @property
    def current_count(self):
        self._prune(self._clock())
        return len(self._hits)

    def reset(self):
        self._hits.clear()
