"""Offline demo: burst one client, show another client unaffected."""
import time
from .gateway import RateLimiterGateway, ClientLimit

def run_demo():
    gateway = RateLimiterGateway(default_limit=ClientLimit(
        burst_capacity=20, refill_per_second=5,
        window_limit=300, window_seconds=60))

    burst = 100
    start = time.perf_counter()
    decisions = [gateway.check("client-a") for _ in range(burst)]
    elapsed = time.perf_counter() - start
    allowed = sum(d.allowed for d in decisions)
    denied = burst - allowed
    first_denied = next(d for d in decisions if not d.allowed)
    print(f"burst of {burst} instant requests from client-a "
          f"(capacity 20, refill 5/sec): {allowed} allowed, {denied} denied")
    print(f"first denial: status {first_denied.status}, "
          f"limited_by={first_denied.limited_by}, "
          f"headers={first_denied.headers()}")

    other = [gateway.check("client-b") for _ in range(20)]
    print(f"client-b at the same moment: {sum(d.allowed for d in other)}/20 allowed "
          f"(limits are per-client)")

    rounds = 50000
    start = time.perf_counter()
    for i in range(rounds):
        gateway.check(f"load-{i % 500}")
    elapsed = time.perf_counter() - start
    print(f"measured: {allowed} allowed / {denied} denied in the burst; "
          f"{rounds:,} checks across 500 clients in {elapsed:.3f}s "
          f"({rounds / elapsed:,.0f} checks/sec)")

if __name__ == "__main__":
    run_demo()
