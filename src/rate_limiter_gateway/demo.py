"""Offline demo with synthetic clients. No real traffic, no network.

Shows: burst denial, per-client isolation, weighted cost, tiers,
blocklist/allowlist, peek without consuming, metrics, and the SQLite
decision audit. Then measures raw check throughput in-process.
"""
import time

from .config import Settings
from .gateway import ClientLimit, RateLimiterGateway
from .service import GatewayService
from .storage import DecisionRepository


def run_demo():
    gateway = RateLimiterGateway(default_limit=ClientLimit(
        burst_capacity=20, refill_per_second=5,
        window_limit=300, window_seconds=60))
    service = GatewayService(settings=Settings(log_level='WARNING'), gateway=gateway,
                             repository=DecisionRepository(":memory:"))

    burst = 100
    decisions = [service.check("client-a") for _ in range(burst)]
    allowed = sum(d.allowed for d in decisions)
    denied = burst - allowed
    first_denied = next(d for d in decisions if not d.allowed)
    print(f"burst of {burst} instant requests from client-a "
          f"(capacity 20, refill 5/sec): {allowed} allowed, {denied} denied")
    print(f"first denial: status {first_denied.status}, "
          f"limited_by={first_denied.limited_by}, "
          f"headers={first_denied.headers()}")

    other = [service.check("client-b") for _ in range(20)]
    print(f"client-b at the same moment: {sum(d.allowed for d in other)}/20 allowed "
          f"(limits are per-client)")

    service.set_client_tier("client-pro", "pro")
    pro = [service.check("client-pro") for _ in range(50)]
    print(f"client-pro on the pro tier: {sum(d.allowed for d in pro)}/50 allowed")

    service.set_list_membership("client-blocked", blocklisted=True)
    blocked = service.check("client-blocked")
    print(f"blocklisted client: allowed={blocked.allowed} status={blocked.status} "
          f"limited_by={blocked.limited_by}")

    before = service.peek("client-peek")
    after = service.peek("client-peek")
    print(f"peek does not consume: remaining {before.remaining} -> {after.remaining}")

    weighted = service.check("client-weighted", cost=5)
    print(f"weighted check cost=5: allowed={weighted.allowed} "
          f"remaining={weighted.remaining}")

    metrics = service.metrics()
    print(f"metrics: allowed={metrics['allowed']} denied={metrics['denied']} "
          f"denied_by={metrics['denied_by']} "
          f"persisted_audit={metrics['persisted']}")

    rounds = 50000
    load_gateway = RateLimiterGateway(default_limit=ClientLimit(
        burst_capacity=20, refill_per_second=5,
        window_limit=300, window_seconds=60))
    start = time.perf_counter()
    for i in range(rounds):
        load_gateway.check(f"load-{i % 500}")
    elapsed = time.perf_counter() - start
    print(f"measured: {allowed} allowed / {denied} denied in the burst; "
          f"{rounds:,} checks across 500 synthetic clients in {elapsed:.3f}s "
          f"({rounds / elapsed:,.0f} checks/sec, in-process, no HTTP)")


if __name__ == "__main__":
    run_demo()
