# Changelog

## 0.2.0 - 2026-12-29

- Layered architecture: domain core, service layer, SQLite repository, HTTP API, CLI.
- Weighted request costs, peek-without-consuming, named tiers (free/standard/pro),
  allowlist/blocklist, per-client reset, metrics and client listing with pagination.
- Fixed a fairness bug: a request denied by the token bucket no longer consumes
  sliding-window allowance (both limiters are peeked before either records).
- Health/metrics/policies/decisions endpoints, env-based config, structured JSON
  logging, typed errors, Dockerfile + compose, expanded tests.

## 0.1.0

- Initial version: core implementation, demo, and unit tests.
