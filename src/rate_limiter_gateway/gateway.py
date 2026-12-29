"""Per-client gateway combining both limiters, with 429 semantics.

Storage: the gateway talks to a store object with get_or_create(client_id).
InMemoryStore below is the implementation that ships and is tested. A Redis
implementation would satisfy the same interface (one hash / sorted set per
client, Lua or MULTI for atomicity) so multiple gateway processes could
share limits, but no Redis code is included or claimed here: in-memory
limits are per-process, and the README says so.
"""
from __future__ import annotations
import time
from dataclasses import dataclass
from typing import Protocol
from .limiter import TokenBucket, SlidingWindow

@dataclass
class ClientLimit:
    burst_capacity: int = 20          # token bucket size
    refill_per_second: float = 5.0    # sustained rate
    window_limit: int = 300           # sliding window cap
    window_seconds: float = 60.0

@dataclass
class Decision:
    allowed: bool
    client_id: str
    remaining: int
    retry_after: float = 0.0
    limited_by: str | None = None     # "token-bucket" | "sliding-window"

    @property
    def status(self):
        return 200 if self.allowed else 429

    def headers(self):
        h = {"X-RateLimit-Remaining": str(max(self.remaining, 0))}
        if not self.allowed:
            # Retry-After is whole seconds per RFC 9110; round up, never 0.
            h["Retry-After"] = str(max(1, int(self.retry_after + 0.999)))
        return h

class _ClientState:
    def __init__(self, limit, clock):
        self.bucket = TokenBucket(limit.burst_capacity, limit.refill_per_second, clock)
        self.window = SlidingWindow(limit.window_limit, limit.window_seconds, clock)

class Store(Protocol):
    """Interface a shared (e.g. Redis-backed) store would implement."""
    def get_or_create(self, client_id, limit, clock): ...

class InMemoryStore:
    """Per-process store. Correct for one process; see module docstring."""
    def __init__(self):
        self._clients = {}

    def get_or_create(self, client_id, limit, clock):
        state = self._clients.get(client_id)
        if state is None:
            state = _ClientState(limit, clock)
            self._clients[client_id] = state
        return state

    def client_count(self):
        return len(self._clients)

class RateLimiterGateway:
    def __init__(self, default_limit=None, store=None, clock=time.monotonic):
        self.default_limit = default_limit or ClientLimit()
        self._limits = {}
        self.store = store or InMemoryStore()
        self._clock = clock
        self.allowed_count = 0
        self.denied_count = 0

    def set_client_limit(self, client_id, limit):
        self._limits[client_id] = limit

    def check(self, client_id):
        """A request must pass the sliding window AND the token bucket.

        Window is checked first because it is the hard cap; a request the
        window rejects does not burn a token.
        """
        limit = self._limits.get(client_id, self.default_limit)
        state = self.store.get_or_create(client_id, limit, self._clock)
        ok, window_remaining, retry = state.window.try_acquire()
        if not ok:
            self.denied_count += 1
            return Decision(False, client_id, 0, retry, "sliding-window")
        ok, tokens, retry = state.bucket.try_acquire()
        if not ok:
            self.denied_count += 1
            return Decision(False, client_id, 0, retry, "token-bucket")
        self.allowed_count += 1
        return Decision(True, client_id,
                        min(window_remaining, int(tokens)), 0.0, None)
