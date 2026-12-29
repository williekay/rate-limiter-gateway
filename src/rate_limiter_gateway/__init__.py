"""Rate limiter gateway: token bucket + sliding window per client."""
from .config import Settings
from .errors import ConfigError, GatewayError, NotFoundError, ValidationError
from .gateway import TIERS, ClientLimit, Decision, InMemoryStore, RateLimiterGateway
from .limiter import SlidingWindow, TokenBucket
from .service import GatewayService
from .storage import DecisionRepository

__all__ = [
    "TokenBucket", "SlidingWindow", "RateLimiterGateway", "ClientLimit",
    "Decision", "InMemoryStore", "TIERS", "GatewayService",
    "DecisionRepository", "Settings", "GatewayError", "ValidationError",
    "NotFoundError", "ConfigError",
]
__version__ = "0.2.0"
