# Rate Limiter Gateway

I built this because every public API needs a limit, and the interesting
part is choosing the algorithm on purpose. This gateway applies two of them
per client, because they answer different questions:

- **Token bucket** (burst capacity + steady refill): "average rate, with
  some burst allowed." A client can spend its saved-up tokens at once, then
  it is held to the refill rate.
- **Sliding window** (at most N in any trailing window): a hard cap with no
  fixed-window edge, where a client cannot double its allowance by bursting
  across a minute boundary.

A request must pass both. Denials return real 429 semantics: status 429,
`Retry-After` in whole seconds, `X-RateLimit-Remaining`, and which limiter
said no. On top of the core I added the pieces a real deployment asks for:
named tiers, weighted request costs, allow/block lists, peek without
consuming, health/metrics endpoints, a SQLite decision audit trail, and
admin routes to change a client's limit at runtime.

Python 3.11+, standard library only. No dependencies to install.

## Architecture

```mermaid
flowchart LR
    Client -->|HTTP JSON| Server[server.py<br/>http.server adapter]
    CLI[cli.py] --> Service
    Server --> API[api.py<br/>handle_request]
    API --> Service[service.py<br/>logging + persistence]
    Service --> Gateway[gateway.py<br/>tiers, lists, metrics]
    Gateway --> Bucket[TokenBucket]
    Gateway --> Window[SlidingWindow]
    Service --> Repo[(storage.py<br/>SQLite audit + overrides)]
    Config[config.py<br/>env settings] --> Service
```

The domain core (`limiter.py`, `gateway.py`) knows nothing about HTTP,
SQLite, or environment variables. Both limiters expose `peek()`/`record()`,
and the gateway peeks at both before recording in either, so a request
denied by one limiter does not consume allowance in the other. That was a
real bug in my first version: a bucket-denied request had already burned a
sliding-window slot. There is a regression test for it now. More detail in
[docs/architecture.md](docs/architecture.md) and
[docs/api.md](docs/api.md).

## Quickstart

```bash
python scripts/demo.py                      # synthetic demo, measured below
PYTHONPATH=src python -m rate_limiter_gateway serve   # http://127.0.0.1:8080
curl -i localhost:8080/check -H 'X-Client-Id: client-a'
curl localhost:8080/health
curl localhost:8080/metrics
make test                                   # or: PYTHONPATH=src python -m unittest discover -s tests -v
docker compose up --build                   # gateway + SQLite volume
```

Docker build and run verified Dec 29, 2026: image `williekay/rate-limiter-gateway:local` built from this Dockerfile and the container health endpoint returned 200.

Configuration is environment-only (see `.env.example`): host, port, default
limit numbers, optional `RLG_DATABASE_PATH` for the audit trail, log level,
and comma-separated allow/block lists. No secrets anywhere in the config.

## API usage

```bash
curl -s localhost:8080/check -H 'X-Client-Id: demo-client'
# {"allowed": true, "client_id": "demo-client", "remaining": 19,
#  "retry_after_seconds": 0.0, "limited_by": null, "cost": 1,
#  "tier": "standard", "status": 200}

curl -s -X PUT localhost:8080/clients/demo-client -d '{"tier": "pro"}'
curl -s "localhost:8080/clients?limit=10&offset=0"
curl -s "localhost:8080/decisions?allowed=false&limit=5"   # needs RLG_DATABASE_PATH
```

Weighted checks charge more than one unit: `POST /check` with
`{"client_id": "demo-client", "cost": 5}`. `GET /peek` returns the same
decision shape without consuming anything, which is what I would call from
a dashboard. Full route table in [docs/api.md](docs/api.md).

## Demo, measured

`python scripts/demo.py`, all clients synthetic, re-run 2026-12-29:

```
burst of 100 instant requests from client-a (capacity 20, refill 5/sec): 20 allowed, 80 denied
first denial: status 429, limited_by=token-bucket, headers={'X-RateLimit-Remaining': '0', 'Retry-After': '1'}
client-b at the same moment: 20/20 allowed (limits are per-client)
client-pro on the pro tier: 50/50 allowed
blocklisted client: allowed=False status=403 limited_by=blocklist
peek does not consume: remaining 19 -> 19
weighted check cost=5: allowed=True remaining=15
metrics: allowed=91 denied=81 denied_by={'token-bucket': 80, 'blocklist': 1} persisted_audit={'allowed': 91, 'denied': 81, 'denied_by': {'blocklist': 1, 'token-bucket': 80}}
measured: 20 allowed / 80 denied in the burst; 50,000 checks across 500 synthetic clients in 0.261s (191,233 checks/sec, in-process, no HTTP)
```

The throughput number is in-process domain checks on my machine, no HTTP
and no SQLite write in that loop. It moves run to run (roughly 190k-205k
checks/sec in my runs); the point is the check itself is cheap, not that
this is a benchmark anyone should capacity-plan from.

## Tests

37 tests, standard library `unittest`, fake clocks throughout so nothing
sleeps:

```bash
PYTHONPATH=src python -m unittest discover -s tests -v
```

They cover burst-then-deny, refill, capacity ceiling, retry-after math,
sliding-window expiry hit by hit, the hard cap, per-client isolation,
weighted costs, peek, the denial-burns-neither-limiter regression, tiers,
allow/block lists, config validation, SQLite audit filters and override
replay across a restart, pagination, and the API layer's
200/400/403/404/429 responses. CI runs them on Python 3.11 and 3.12, runs
the demo, and greps for common credential shapes.

## Design decisions and tradeoffs

- **Two algorithms, not one.** The bucket shapes average rate; the window
  is the guarantee I can state in one sentence. Running both costs a deque
  of timestamps per client.
- **Exact sliding window over an approximation.** One timestamp per
  allowed request is exact and easy to reason about; a counter-based
  approximation uses less memory at very high limits but is fuzzy at the
  edges. I picked exact and documented the cost.
- **SQLite for audit and overrides, memory for live state.** Buckets are
  short-lived; persisting them would buy little and complicate the hot
  path. Admin changes and the decision trail are what an operator actually
  wants after a restart.
- **Transport-free API layer.** `handle_request` returns
  (status, headers, body), so the whole API is tested without sockets and
  the `http.server` adapter stays thin.

## Honest limitations

- Live limits are **in-memory and per-process**. Run two processes and
  each enforces its own limit. The `Store` protocol marks where a shared
  store (Redis with atomic updates) would go, but no Redis code is
  included or claimed.
- Client identity is a caller-supplied ID header, and the admin routes
  (`PUT`/`DELETE /clients/...`) have no authentication. Authenticating
  clients and protecting admin routes belongs in front of this, not inside
  it, but do not expose it as-is.
- The decision audit grows unbounded unless pruned
  (`DecisionRepository.prune_decisions` exists; nothing schedules it).
- Changing a client's limit resets its live bucket/window. That makes the
  new numbers apply immediately, at the cost of forgiving current usage.

## Roadmap

- Redis-backed store behind the existing `Store` protocol.
- Per-route limits (a cheap read and an expensive export should not cost
  the same by default).
- Scheduled audit pruning and a small metrics export in Prometheus text
  format.

## License

MIT. See [LICENSE](LICENSE).
