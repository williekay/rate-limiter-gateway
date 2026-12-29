# Architecture

I split this into layers so the algorithms stay testable without HTTP or a
database, and the transport stays thin enough to replace.

| Layer | Module | Responsibility |
| --- | --- | --- |
| Domain | `limiter.py` | Token bucket and sliding window, injectable clock, peek/record |
| Domain | `gateway.py` | Per-client policy: tiers, allow/block lists, weighted cost, metrics |
| Storage | `storage.py` | SQLite decision audit trail and persisted client overrides |
| Service | `service.py` | Gateway + repository + structured logging, override replay on startup |
| API | `api.py` | Transport-free `handle_request` returning (status, headers, body) |
| Transport | `server.py`, `cli.py` | `http.server` adapter and CLI subcommands |
| Cross-cutting | `config.py`, `errors.py`, `logging_setup.py` | Env config, typed errors, JSON logs |

## Key decision: peek both, then record both

The first version checked the sliding window first (recording the hit) and
then the token bucket. A request the bucket denied had already consumed a
window slot, so being denied made the hard cap tighter. Now both limiters
expose `peek()` and the gateway only records when both say yes. There is a
regression test for exactly that sequence.

## What is persisted and what is not

Live bucket/window state is in memory and per-process; it is short-lived by
nature and a restart resetting it is the honest behaviour of this design.
What SQLite persists is the decision audit trail and admin-set overrides
(tier, custom limit, allow/block), which the service replays into the
gateway at startup. Sharing live limits across processes needs a shared
store (Redis with atomic updates is the obvious candidate); the `Store`
protocol marks that seam, but no Redis code ships here.
