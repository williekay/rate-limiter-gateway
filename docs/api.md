# API notes

All responses are JSON. Errors use `{"error": "...", "code": "..."}` with a
matching HTTP status (400 validation, 403 blocklisted, 404 unknown route or
client, 429 rate limited).

| Method | Route | Notes |
| --- | --- | --- |
| GET | `/health` | Status, uptime, active clients, persistence mode |
| GET | `/metrics` | Allowed/denied totals, denial rate, denied-by breakdown |
| GET | `/policies` | Default limit and the free/standard/pro tiers |
| GET, POST | `/check` | Consume allowance. `X-Client-Id` header or `client_id` body; optional `cost` |
| GET, POST | `/peek` | Same decision shape, consumes nothing |
| GET | `/clients?limit=&offset=` | Paginated client stats (limit 1..500) |
| GET | `/clients/{id}` | One client's stats and limit |
| PUT | `/clients/{id}` | Set `{"tier": "pro"}`, a full limit object, or allow/block flags |
| DELETE | `/clients/{id}` | Reset live state and drop the persisted override |
| GET | `/decisions?limit=&offset=&client_id=&allowed=` | SQLite audit trail; needs `RLG_DATABASE_PATH` |

Rate-limit responses carry `X-RateLimit-Remaining`, and denials also carry
`Retry-After` in whole seconds. The body names which limiter said no in
`limited_by` (`token-bucket`, `sliding-window`, or `blocklist`).

Configuration is environment-only; see `.env.example`. There is no
authentication on the admin routes: I would put this behind a trusted
network or an auth proxy before exposing it, and the README says so.
