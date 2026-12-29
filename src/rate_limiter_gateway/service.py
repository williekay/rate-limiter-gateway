"""Service layer: gateway + optional SQLite audit + structured logging.

The HTTP layer talks to this, never to the gateway directly, so every
decision that goes through the API is logged and (when a database path is
configured) persisted the same way.
"""
from __future__ import annotations

import time

from .config import Settings
from .gateway import TIERS, RateLimiterGateway
from .logging_setup import get_logger, log_event
from .storage import DecisionRepository


class GatewayService:
    def __init__(self, settings=None, gateway=None, repository=None, clock=None):
        self.settings = settings or Settings()
        self.logger = get_logger(level=self.settings.log_level)
        self.gateway = gateway or RateLimiterGateway(
            default_limit=self.settings.default_limit(),
            allowlist=self.settings.allowlist,
            blocklist=self.settings.blocklist,
            **({"clock": clock} if clock else {}),
        )
        if repository is not None:
            self.repository = repository
        elif self.settings.database_path:
            self.repository = DecisionRepository(self.settings.database_path)
        else:
            self.repository = None
        self.started_at = time.time()
        if self.repository is not None:
            self._replay_overrides()

    def _replay_overrides(self):
        for override in self.repository.load_overrides():
            client_id = override["client_id"]
            if override["tier"]:
                self.gateway.set_client_tier(client_id, override["tier"])
            if override["limit"] is not None:
                self.gateway.set_client_limit(client_id, override["limit"])
            if override["allowlisted"]:
                self.gateway.allow(client_id)
            if override["blocklisted"]:
                self.gateway.block(client_id)

    def _persist_override(self, client_id):
        if self.repository is None:
            return
        gw = self.gateway
        tier = gw.tier_for(client_id)
        self.repository.save_override(
            client_id,
            tier=tier if tier != "standard" else None,
            limit=gw.limit_for(client_id) if client_id in gw._limits else None,
            allowlisted=client_id in gw.allowlist,
            blocklisted=client_id in gw.blocklist,
        )

    def check(self, client_id, cost=1):
        decision = self.gateway.check(client_id, cost=cost)
        if self.repository is not None:
            self.repository.record_decision(decision)
        log_event(self.logger, "info" if decision.allowed else "warning",
                  "rate limit decision",
                  client_id=decision.client_id, allowed=decision.allowed,
                  limited_by=decision.limited_by, cost=decision.cost,
                  remaining=decision.remaining)
        return decision

    def peek(self, client_id, cost=1):
        return self.gateway.peek(client_id, cost=cost)

    def set_client_limit(self, client_id, limit):
        self.gateway.set_client_limit(client_id, limit)
        self._persist_override(client_id)
        return self.gateway.limit_for(client_id)

    def set_client_tier(self, client_id, tier):
        self.gateway.set_client_tier(client_id, tier)
        self._persist_override(client_id)
        return {"client_id": client_id, "tier": tier,
                "limit": self.gateway.limit_for(client_id).to_dict()}

    def set_list_membership(self, client_id, allowlisted=None, blocklisted=None):
        if allowlisted is True:
            self.gateway.allow(client_id)
        elif allowlisted is False:
            self.gateway.allowlist.discard(client_id)
        if blocklisted is True:
            self.gateway.block(client_id)
        elif blocklisted is False:
            self.gateway.unblock(client_id)
        self._persist_override(client_id)
        return {"client_id": client_id,
                "allowlisted": client_id in self.gateway.allowlist,
                "blocklisted": client_id in self.gateway.blocklist}

    def reset_client(self, client_id):
        removed = self.gateway.reset_client(client_id)
        if self.repository is not None:
            self.repository.delete_override(client_id)
        return removed

    def health(self):
        return {
            "status": "ok",
            "uptime_seconds": round(time.time() - self.started_at, 3),
            "clients_active": self.gateway.store.client_count(),
            "persistence": "sqlite" if self.repository else "none",
        }

    def metrics(self):
        data = self.gateway.metrics()
        if self.repository is not None:
            data["persisted"] = self.repository.decision_counts()
        return data

    def policies(self):
        return {
            "default": self.gateway.default_limit.to_dict(),
            "tiers": {name: limit.to_dict() for name, limit in TIERS.items()},
        }
