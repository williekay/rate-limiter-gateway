"""SQLite repository: decision audit trail + persisted client overrides.

Live bucket/window state stays in memory (it is short-lived by nature);
what survives a restart is the audit trail and admin-set limits/tiers/lists,
which the service replays into the gateway on startup.
"""
from __future__ import annotations

import json
import sqlite3
import threading
import time

from .errors import ValidationError
from .gateway import ClientLimit

_SCHEMA = """
CREATE TABLE IF NOT EXISTS decisions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    client_id TEXT NOT NULL,
    allowed INTEGER NOT NULL,
    limited_by TEXT,
    cost REAL NOT NULL DEFAULT 1,
    remaining INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_decisions_client_ts ON decisions(client_id, ts);
CREATE TABLE IF NOT EXISTS client_overrides (
    client_id TEXT PRIMARY KEY,
    tier TEXT,
    limit_json TEXT,
    allowlisted INTEGER NOT NULL DEFAULT 0,
    blocklisted INTEGER NOT NULL DEFAULT 0
);
"""


class DecisionRepository:
    def __init__(self, path=":memory:"):
        self.path = path
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.executescript(_SCHEMA)
            self._conn.commit()

    def close(self):
        with self._lock:
            self._conn.close()

    def record_decision(self, decision, ts=None):
        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO decisions (ts, client_id, allowed, limited_by, cost, remaining)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                (time.time() if ts is None else ts, decision.client_id,
                 int(decision.allowed), decision.limited_by,
                 float(decision.cost), int(decision.remaining)),
            )
            self._conn.commit()
            return cur.lastrowid

    def recent_decisions(self, limit=50, offset=0, client_id=None, allowed=None):
        if limit <= 0 or offset < 0:
            raise ValidationError("limit must be positive and offset non-negative")
        clauses, params = [], []
        if client_id:
            clauses.append("client_id = ?")
            params.append(client_id)
        if allowed is not None:
            clauses.append("allowed = ?")
            params.append(int(bool(allowed)))
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._lock:
            total = self._conn.execute(
                f"SELECT COUNT(*) FROM decisions {where}", params).fetchone()[0]
            rows = self._conn.execute(
                f"SELECT * FROM decisions {where} ORDER BY id DESC LIMIT ? OFFSET ?",
                [*params, limit, offset]).fetchall()
        items = [dict(row) | {"allowed": bool(row["allowed"])} for row in rows]
        return {"items": items, "total": total, "limit": limit, "offset": offset}

    def decision_counts(self):
        with self._lock:
            rows = self._conn.execute(
                "SELECT allowed, limited_by, COUNT(*) AS n FROM decisions"
                " GROUP BY allowed, limited_by").fetchall()
        allowed = sum(r["n"] for r in rows if r["allowed"])
        denied = sum(r["n"] for r in rows if not r["allowed"])
        denied_by = {r["limited_by"]: r["n"] for r in rows
                     if not r["allowed"] and r["limited_by"]}
        return {"allowed": allowed, "denied": denied, "denied_by": denied_by}

    def prune_decisions(self, older_than_ts):
        with self._lock:
            cur = self._conn.execute(
                "DELETE FROM decisions WHERE ts < ?", (older_than_ts,))
            self._conn.commit()
            return cur.rowcount

    # -- client overrides ---------------------------------------------------
    def save_override(self, client_id, tier=None, limit=None,
                      allowlisted=False, blocklisted=False):
        with self._lock:
            self._conn.execute(
                "INSERT INTO client_overrides"
                " (client_id, tier, limit_json, allowlisted, blocklisted)"
                " VALUES (?, ?, ?, ?, ?)"
                " ON CONFLICT(client_id) DO UPDATE SET tier=excluded.tier,"
                " limit_json=excluded.limit_json,"
                " allowlisted=excluded.allowlisted,"
                " blocklisted=excluded.blocklisted",
                (client_id, tier,
                 json.dumps(limit.to_dict()) if limit else None,
                 int(allowlisted), int(blocklisted)),
            )
            self._conn.commit()

    def load_overrides(self):
        with self._lock:
            rows = self._conn.execute("SELECT * FROM client_overrides").fetchall()
        out = []
        for row in rows:
            out.append({
                "client_id": row["client_id"],
                "tier": row["tier"],
                "limit": ClientLimit.from_dict(json.loads(row["limit_json"]))
                         if row["limit_json"] else None,
                "allowlisted": bool(row["allowlisted"]),
                "blocklisted": bool(row["blocklisted"]),
            })
        return out

    def delete_override(self, client_id):
        with self._lock:
            cur = self._conn.execute(
                "DELETE FROM client_overrides WHERE client_id = ?", (client_id,))
            self._conn.commit()
            return cur.rowcount > 0
