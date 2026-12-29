"""Per-client gateway combining both limiters, with 429 semantics.

Layers: this module is the domain core. It knows nothing about HTTP, SQLite,
or environment variables. The service layer (service.py) wraps it with
persistence and logging; api.py/server.py adapt it to HTTP.

Limits themselves are in-memory and per-process (see InMemoryStore). The
SQLite repository in storage.py persists the decision audit trail and
per-client limit overrides, not live bucket state, and the README says so.
"""
from __future__ import annotations

import threading
import time
from dataclasses import asdict, dataclass, field
from typing import Protocol

from .errors import NotFoundError, ValidationError
from .limiter import SlidingWindow, TokenBucket


@dataclass
class ClientLimit:
    burst_capacity: int = 20          # token bucket size
    refill_per_second: float = 5.0    # sustained rate
    window_limit: int = 300           # sliding window cap
    window_seconds: float = 60.0

    def __post_init__(self):
        if self.burst_capacity <= 0 or self.window_limit <= 0:
            raise ValidationError("burst_capacity and window_limit must be positive")
        if self.refill_per_second <= 0 or self.window_seconds <= 0:
            raise ValidationError("refill_per_second and window_seconds must be positive")

    @classmethod
    def from_dict(cls, data):
        if not isinstance(data, dict):
            raise ValidationError("limit must be a JSON object")
        allowed = {"burst_capacity", "refill_per_second", "window_limit", "window_seconds"}
        unknown = set(data) - allowed
        if unknown:
            raise ValidationError(f"unknown limit fields: {sorted(unknown)}")
        try:
            return cls(**data)
        except TypeError as exc:
            raise ValidationError(str(exc)) from exc

    def to_dict(self):
        return asdict(self)


# Named tiers: a policy is just a ClientLimit with a name a caller can pick.
TIERS = {
    "free": ClientLimit(burst_capacity=10, refill_per_second=2, window_limit=120, window_seconds=60),
    "standard": ClientLimit(burst_capacity=20, refill_per_second=5, window_limit=300, window_seconds=60),
    "pro": ClientLimit(burst_capacity=100, refill_per_second=25, window_limit=1500, window_seconds=60),
}


@dataclass
class Decision:
    allowed: bool
    client_id: str
    remaining: int
    retry_after: float = 0.0
    limited_by: str | None = None  # token-bucket | sliding-window | blocklist
    cost: float = 1.0
    tier: str = "standard"

    @property
    def status(self):
        if self.allowed:
            return 200
        return 403 if self.limited_by == "blocklist" else 429

    def headers(self):
        h = {"X-RateLimit-Remaining": str(max(self.remaining, 0))}
        if not self.allowed and self.limited_by != "blocklist":
            # Retry-After is whole seconds per RFC 9110; round up, never 0.
            h["Retry-After"] = str(max(1, int(self.retry_after + 0.999)))
        return h

    def to_dict(self):
        return {
            "allowed": self.allowed,
            "client_id": self.client_id,
            "remaining": self.remaining,
            "retry_after_seconds": round(self.retry_after, 3),
            "limited_by": self.limited_by,
            "cost": self.cost,
            "tier": self.tier,
            "status": self.status,
        }


@dataclass
class ClientStats:
    client_id: str
    tier: str = "standard"
    allowed: int = 0
    denied: int = 0
    denied_by: dict = field(default_factory=dict)

    def to_dict(self):
        return asdict(self)


class _ClientState:
    def __init__(self, limit, clock):
        self.limit = limit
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

    def get(self, client_id):
        return self._clients.get(client_id)

    def remove(self, client_id):
        return self._clients.pop(client_id, None) is not None

    def client_ids(self):
        return sorted(self._clients)

    def client_count(self):
        return len(self._clients)


def _validate_client_id(client_id):
    if not isinstance(client_id, str) or not client_id.strip():
        raise ValidationError("client_id must be a non-empty string")
    if len(client_id) > 128:
        raise ValidationError("client_id must be at most 128 characters")
    return client_id.strip()


class RateLimiterGateway:
    def __init__(self, default_limit=None, store=None, clock=time.monotonic,
                 allowlist=(), blocklist=()):
        self.default_limit = default_limit or ClientLimit()
        self._limits = {}
        self._tiers = {}
        self.store = store or InMemoryStore()
        self._clock = clock
        self.allowed_count = 0
        self.denied_count = 0
        self.allowlist = set(allowlist)
        self.blocklist = set(blocklist)
        self._stats = {}
        self._lock = threading.Lock()

    # -- policy administration -------------------------------------------
    def set_client_limit(self, client_id, limit):
        client_id = _validate_client_id(client_id)
        if not isinstance(limit, ClientLimit):
            raise ValidationError("limit must be a ClientLimit")
        with self._lock:
            self._limits[client_id] = limit
            # Changing a limit resets live state so the new numbers apply now,
            # instead of silently keeping the old bucket/window objects.
            self.store.remove(client_id)

    def set_client_tier(self, client_id, tier):
        client_id = _validate_client_id(client_id)
        if tier not in TIERS:
            raise ValidationError(f"unknown tier {tier!r}; choose from {sorted(TIERS)}")
        with self._lock:
            self._tiers[client_id] = tier
            self._limits[client_id] = TIERS[tier]
            self.store.remove(client_id)

    def tier_for(self, client_id):
        return self._tiers.get(client_id, "standard")

    def limit_for(self, client_id):
        return self._limits.get(client_id, self.default_limit)

    def block(self, client_id):
        self.blocklist.add(_validate_client_id(client_id))

    def unblock(self, client_id):
        self.blocklist.discard(_validate_client_id(client_id))

    def allow(self, client_id):
        self.allowlist.add(_validate_client_id(client_id))

    def reset_client(self, client_id):
        client_id = _validate_client_id(client_id)
        with self._lock:
            removed = self.store.remove(client_id)
            self._stats.pop(client_id, None)
            return removed

    # -- core decision ----------------------------------------------------
    def check(self, client_id, cost=1):
        """A request must pass the sliding window AND the token bucket.

        Both limiters are peeked before either records, so a denial burns
        allowance in neither. Allowlisted clients bypass both limiters;
        blocklisted clients are denied before either is consulted.
        """
        client_id = _validate_client_id(client_id)
        if not isinstance(cost, (int, float)) or isinstance(cost, bool) or cost <= 0:
            raise ValidationError("cost must be a positive number")
        with self._lock:
            stats = self._stats.setdefault(
                client_id, ClientStats(client_id, self.tier_for(client_id)))
            stats.tier = self.tier_for(client_id)
            if client_id in self.blocklist:
                return self._deny(stats, client_id, 0.0, "blocklist", cost)
            limit = self.limit_for(client_id)
            state = self.store.get_or_create(client_id, limit, self._clock)
            if client_id in self.allowlist:
                self.allowed_count += 1
                stats.allowed += 1
                return Decision(True, client_id, limit.window_limit, 0.0, None,
                                cost, stats.tier)
            ok, _window_remaining, retry = state.window.peek(cost)
            if not ok:
                return self._deny(stats, client_id, retry, "sliding-window", cost)
            ok, _tokens, retry = state.bucket.peek(cost)
            if not ok:
                return self._deny(stats, client_id, retry, "token-bucket", cost)
            window_remaining = state.window.record(cost)
            tokens = state.bucket.record(cost)
            self.allowed_count += 1
            stats.allowed += 1
            return Decision(True, client_id,
                            min(window_remaining, int(tokens)), 0.0, None,
                            cost, stats.tier)

    def _deny(self, stats, client_id, retry, limited_by, cost):
        self.denied_count += 1
        stats.denied += 1
        stats.denied_by[limited_by] = stats.denied_by.get(limited_by, 0) + 1
        return Decision(False, client_id, 0, retry, limited_by, cost, stats.tier)

    def peek(self, client_id, cost=1):
        """What check() would decide, without consuming allowance or stats."""
        client_id = _validate_client_id(client_id)
        with self._lock:
            if client_id in self.blocklist:
                return Decision(False, client_id, 0, 0.0, "blocklist", cost,
                                self.tier_for(client_id))
            limit = self.limit_for(client_id)
            state = self.store.get_or_create(client_id, limit, self._clock)
            if client_id in self.allowlist:
                return Decision(True, client_id, limit.window_limit, 0.0, None,
                                cost, self.tier_for(client_id))
            ok, window_remaining, retry = state.window.peek(cost)
            if not ok:
                return Decision(False, client_id, 0, retry, "sliding-window",
                                cost, self.tier_for(client_id))
            ok, tokens, retry = state.bucket.peek(cost)
            if not ok:
                return Decision(False, client_id, 0, retry, "token-bucket",
                                cost, self.tier_for(client_id))
            return Decision(True, client_id,
                            min(window_remaining, int(tokens - cost)), 0.0, None,
                            cost, self.tier_for(client_id))

    # -- reporting ---------------------------------------------------------
    def client_stats(self, client_id):
        client_id = _validate_client_id(client_id)
        stats = self._stats.get(client_id)
        if stats is None:
            raise NotFoundError(f"unknown client: {client_id}")
        return stats

    def list_clients(self, limit=50, offset=0):
        if limit <= 0 or offset < 0:
            raise ValidationError("limit must be positive and offset non-negative")
        ids = sorted(set(self.store.client_ids()) | set(self._stats))
        page = ids[offset:offset + limit]
        items = []
        for client_id in page:
            stats = self._stats.get(client_id, ClientStats(client_id, self.tier_for(client_id)))
            state = self.store.get(client_id)
            item = stats.to_dict()
            item["limit"] = self.limit_for(client_id).to_dict()
            item["window_count"] = state.window.current_count if state else 0
            item["tokens"] = round(state.bucket.tokens, 3) if state else None
            item["allowlisted"] = client_id in self.allowlist
            item["blocklisted"] = client_id in self.blocklist
            items.append(item)
        return {"items": items, "total": len(ids), "limit": limit, "offset": offset}

    def metrics(self):
        denied_by = {}
        for stats in self._stats.values():
            for reason, count in stats.denied_by.items():
                denied_by[reason] = denied_by.get(reason, 0) + count
        total = self.allowed_count + self.denied_count
        return {
            "allowed": self.allowed_count,
            "denied": self.denied_count,
            "total": total,
            "denial_rate": round(self.denied_count / total, 4) if total else 0.0,
            "denied_by": denied_by,
            "clients_seen": len(self._stats),
            "clients_active": self.store.client_count(),
            "allowlisted": len(self.allowlist),
            "blocklisted": len(self.blocklist),
        }
