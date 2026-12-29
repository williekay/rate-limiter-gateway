# Rate Limiter Gateway

I built this because every public API needs a limit, and the interesting
part is choosing the algorithm on purpose. This gateway applies two of
them per client, because they answer different questions:

- **Token bucket** (burst capacity + steady refill): "average rate, with
  some burst allowed." A client can spend its saved-up tokens at once,
  then it is held to the refill rate.
- **Sliding window** (at most N in any trailing window): a hard cap with
  no fixed-window edge, where a client cannot double its allowance by
  bursting across a minute boundary.

A request must pass both. Denials return real 429 semantics: status 429,
`Retry-After` in whole seconds, `X-RateLimit-Remaining`, and which limiter
said no.

Python 3.11+, standard library only. No dependencies to install.

## Architecture

```
limiter.py  TokenBucket, SlidingWindow (injectable clock, tests never sleep)
gateway.py  per-client limits, combined check, Decision + headers,
            InMemoryStore behind a Store interface
api.py      handle_request -> (status, headers, body), testable offline
server.py   thin http.server wrapper: GET /check with X-Client-Id
```

The sliding window is checked first because it is the hard cap, so a
request it rejects does not burn a token.

## Quickstart

```bash
python scripts/demo.py
PYTHONPATH=src python -m rate_limiter_gateway   # http://127.0.0.1:8080
curl -i localhost:8080/check -H 'X-Client-Id: client-a'
```

## Demo, measured

Default limit in the demo: burst capacity 20, refill 5/sec, window cap 300
per 60s.

- A burst of 100 instant requests from one client: **20 allowed, 80
  denied**, first denial `429`, `limited_by=token-bucket`,
  `Retry-After: 1`.
- A second client at the same moment: **20/20 allowed**. Limits are
  per-client, so one noisy client does not starve the others.
- Throughput on my machine: 50,000 checks across 500 clients in 0.160s,
  about **313,000 checks/sec**.

## Tests

13 tests, standard library `unittest`, all on a fake clock:

```bash
PYTHONPATH=src python -m unittest discover -s tests -v
```

They cover burst-then-deny, refill over time, capacity ceiling,
retry-after math, sliding-window expiry hit by hit, the hard cap,
per-client isolation and overrides, and the API layer's 200/400/404/429
responses.

## Honest limitations

- The store that ships is **in-memory and per-process**. The gateway talks
  to a `Store` interface, and a Redis-backed implementation (one hash or
  sorted set per client, atomic updates) is the obvious way to share
  limits across processes, but no Redis code is included or claimed here.
  Run two processes today and each enforces its own limit.
- Client identity is a caller-supplied ID header. Authenticating that ID
  (API keys, tokens) belongs in front of this, not inside it.
- The sliding window keeps one timestamp per allowed request in the
  window, which is exact but uses more memory than a counter-based
  approximation at very high limits.
