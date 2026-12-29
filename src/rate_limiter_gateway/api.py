"""HTTP-shaped layer: handle_request returns (status, headers, body)."""
from __future__ import annotations

def handle_request(gateway, method, path, headers=None):
    headers = headers or {}
    if path != "/check":
        return 404, {}, {"error": f"no route for {method} {path}"}
    client_id = headers.get("X-Client-Id") or headers.get("x-client-id")
    if not client_id:
        return 400, {}, {"error": "missing X-Client-Id header"}
    decision = gateway.check(client_id)
    body = {"allowed": decision.allowed, "client_id": client_id,
            "remaining": decision.remaining}
    if not decision.allowed:
        body["error"] = "rate limit exceeded"
        body["limited_by"] = decision.limited_by
        body["retry_after_seconds"] = round(decision.retry_after, 3)
    return decision.status, decision.headers(), body
