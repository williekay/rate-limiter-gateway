"""HTTP-shaped layer: handle_request returns (status, headers, body).

Kept transport-free so the whole API is testable offline without sockets.
server.py is the thin http.server adapter. Accepts either a GatewayService
or a bare RateLimiterGateway (the original call shape) and wraps the latter.
"""
from __future__ import annotations

from urllib.parse import parse_qs, unquote, urlsplit

from .errors import GatewayError, ValidationError
from .gateway import ClientLimit
from .service import GatewayService


def _as_service(gateway_or_service):
    if isinstance(gateway_or_service, GatewayService):
        return gateway_or_service
    return GatewayService(gateway=gateway_or_service)


def _client_id(headers, body):
    headers = {str(k).lower(): v for k, v in (headers or {}).items()}
    client_id = headers.get("x-client-id") or (body or {}).get("client_id")
    if not client_id:
        raise ValidationError("missing X-Client-Id header (or client_id in body)")
    return client_id


def _pagination(query):
    try:
        limit = int(query.get("limit", ["50"])[0])
        offset = int(query.get("offset", ["0"])[0])
    except ValueError as exc:
        raise ValidationError("limit and offset must be integers") from exc
    if not (1 <= limit <= 500) or offset < 0:
        raise ValidationError("limit must be 1..500 and offset non-negative")
    return limit, offset


def _cost(body, query):
    raw = (body or {}).get("cost", query.get("cost", [None])[0])
    if raw is None:
        return 1
    try:
        return float(raw) if float(raw) != int(float(raw)) else int(float(raw))
    except (TypeError, ValueError) as exc:
        raise ValidationError("cost must be a positive number") from exc


def handle_request(gateway, method, path, headers=None, body=None):
    service = _as_service(gateway)
    method = method.upper()
    split = urlsplit(path)
    route = split.path.rstrip("/") or "/"
    query = parse_qs(split.query)
    try:
        if route in ("/", "/health") and method == "GET":
            return 200, {}, service.health()
        if route == "/metrics" and method == "GET":
            return 200, {}, service.metrics()
        if route == "/policies" and method == "GET":
            return 200, {}, service.policies()
        if route == "/check" and method in ("GET", "POST"):
            client_id = _client_id(headers, body)
            decision = service.check(client_id, cost=_cost(body, query))
            payload = decision.to_dict()
            if not decision.allowed:
                payload["error"] = ("client is blocklisted"
                                    if decision.limited_by == "blocklist"
                                    else "rate limit exceeded")
            return decision.status, decision.headers(), payload
        if route == "/peek" and method in ("GET", "POST"):
            client_id = _client_id(headers, body)
            decision = service.peek(client_id, cost=_cost(body, query))
            return 200, decision.headers(), decision.to_dict()
        if route == "/clients" and method == "GET":
            limit, offset = _pagination(query)
            return 200, {}, service.gateway.list_clients(limit=limit, offset=offset)
        if route == "/decisions" and method == "GET":
            if service.repository is None:
                raise ValidationError(
                    "decision audit is not persisted; set RLG_DATABASE_PATH")
            limit, offset = _pagination(query)
            allowed_raw = query.get("allowed", [None])[0]
            allowed = None
            if allowed_raw is not None:
                if allowed_raw.lower() not in ("true", "false"):
                    raise ValidationError("allowed must be true or false")
                allowed = allowed_raw.lower() == "true"
            return 200, {}, service.repository.recent_decisions(
                limit=limit, offset=offset,
                client_id=query.get("client_id", [None])[0], allowed=allowed)
        if route.startswith("/clients/"):
            client_id = unquote(route[len("/clients/"):])
            if not client_id or "/" in client_id:
                return 404, {}, {"error": f"no route for {method} {path}"}
            if method == "GET":
                stats = service.gateway.client_stats(client_id)
                return 200, {}, stats.to_dict() | {
                    "limit": service.gateway.limit_for(client_id).to_dict()}
            if method == "DELETE":
                removed = service.reset_client(client_id)
                return 200, {}, {"client_id": client_id, "reset": removed}
            if method == "PUT":
                if not isinstance(body, dict) or not body:
                    raise ValidationError("PUT body must be a JSON object")
                if "tier" in body:
                    return 200, {}, service.set_client_tier(client_id, body["tier"])
                if "allowlisted" in body or "blocklisted" in body:
                    return 200, {}, service.set_list_membership(
                        client_id, allowlisted=body.get("allowlisted"),
                        blocklisted=body.get("blocklisted"))
                limit = ClientLimit.from_dict(body)
                service.set_client_limit(client_id, limit)
                return 200, {}, {"client_id": client_id, "limit": limit.to_dict()}
        return 404, {}, {"error": f"no route for {method} {path}"}
    except GatewayError as exc:
        return exc.status, {}, {"error": str(exc), "code": exc.code}
