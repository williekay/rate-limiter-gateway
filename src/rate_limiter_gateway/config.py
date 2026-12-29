"""Configuration from environment variables, validated at startup."""
from __future__ import annotations

import os
from dataclasses import dataclass, field

from .errors import ConfigError


def _int(env, name, default):
    raw = env.get(name)
    if raw is None or raw == "":
        return default
    try:
        return int(raw)
    except ValueError as exc:
        raise ConfigError(f"{name} must be an integer, got {raw!r}") from exc


def _float(env, name, default):
    raw = env.get(name)
    if raw is None or raw == "":
        return default
    try:
        return float(raw)
    except ValueError as exc:
        raise ConfigError(f"{name} must be a number, got {raw!r}") from exc


def _csv(env, name):
    raw = env.get(name, "")
    return tuple(part.strip() for part in raw.split(",") if part.strip())


@dataclass(frozen=True)
class Settings:
    host: str = "127.0.0.1"
    port: int = 8080
    burst_capacity: int = 20
    refill_per_second: float = 5.0
    window_limit: int = 300
    window_seconds: float = 60.0
    database_path: str = ""  # empty = in-memory only, no audit persistence
    log_level: str = "INFO"
    allowlist: tuple = field(default_factory=tuple)
    blocklist: tuple = field(default_factory=tuple)

    def __post_init__(self):
        if not (1 <= self.port <= 65535):
            raise ConfigError("port must be between 1 and 65535")
        if self.burst_capacity <= 0 or self.window_limit <= 0:
            raise ConfigError("burst_capacity and window_limit must be positive")
        if self.refill_per_second <= 0 or self.window_seconds <= 0:
            raise ConfigError("refill_per_second and window_seconds must be positive")
        overlap = set(self.allowlist) & set(self.blocklist)
        if overlap:
            raise ConfigError(f"clients on both allowlist and blocklist: {sorted(overlap)}")

    @classmethod
    def from_env(cls, env=None):
        env = os.environ if env is None else env
        return cls(
            host=env.get("RLG_HOST", "127.0.0.1"),
            port=_int(env, "RLG_PORT", 8080),
            burst_capacity=_int(env, "RLG_BURST_CAPACITY", 20),
            refill_per_second=_float(env, "RLG_REFILL_PER_SECOND", 5.0),
            window_limit=_int(env, "RLG_WINDOW_LIMIT", 300),
            window_seconds=_float(env, "RLG_WINDOW_SECONDS", 60.0),
            database_path=env.get("RLG_DATABASE_PATH", ""),
            log_level=env.get("RLG_LOG_LEVEL", "INFO"),
            allowlist=_csv(env, "RLG_ALLOWLIST"),
            blocklist=_csv(env, "RLG_BLOCKLIST"),
        )

    def default_limit(self):
        from .gateway import ClientLimit

        return ClientLimit(
            burst_capacity=self.burst_capacity,
            refill_per_second=self.refill_per_second,
            window_limit=self.window_limit,
            window_seconds=self.window_seconds,
        )
