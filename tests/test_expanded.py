import json
import os
import tempfile
import unittest

from rate_limiter_gateway import (
    ClientLimit, GatewayService, RateLimiterGateway, Settings, TokenBucket,
)
from rate_limiter_gateway.api import handle_request
from rate_limiter_gateway.cli import main as cli_main
from rate_limiter_gateway.errors import ConfigError, ValidationError
from rate_limiter_gateway.storage import DecisionRepository


class FakeClock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


def gateway(clock=None, **kw):
    defaults = dict(burst_capacity=3, refill_per_second=1,
                    window_limit=100, window_seconds=60)
    defaults.update(kw)
    return RateLimiterGateway(default_limit=ClientLimit(**defaults),
                              clock=clock or FakeClock())


class WeightedAndPeekTests(unittest.TestCase):
    def test_weighted_cost_spends_multiple_tokens(self):
        gw = gateway(burst_capacity=10)
        decision = gw.check("a", cost=4)
        self.assertTrue(decision.allowed)
        self.assertEqual(decision.remaining, 6)

    def test_weighted_cost_can_be_denied(self):
        gw = gateway(burst_capacity=3)
        self.assertFalse(gw.check("a", cost=4).allowed)

    def test_invalid_cost_rejected(self):
        gw = gateway()
        for bad in (0, -1, "x", True):
            with self.assertRaises(ValidationError):
                gw.check("a", cost=bad)

    def test_peek_does_not_consume(self):
        gw = gateway()
        self.assertEqual(gw.peek("a").remaining, 2)
        self.assertEqual(gw.peek("a").remaining, 2)
        self.assertTrue(gw.check("a").allowed)
        self.assertEqual(gw.allowed_count, 1)

    def test_denial_burns_neither_limiter(self):
        # Window cap 2, bucket capacity 1: second request is bucket-denied
        # and must not consume the second window slot.
        clock = FakeClock()
        gw = gateway(clock, burst_capacity=1, refill_per_second=1,
                     window_limit=2, window_seconds=60)
        self.assertTrue(gw.check("a").allowed)
        denied = gw.check("a")
        self.assertEqual(denied.limited_by, "token-bucket")
        clock.advance(1)  # one token refills
        self.assertTrue(gw.check("a").allowed)

    def test_bucket_peek_and_reset(self):
        bucket = TokenBucket(2, 1, clock=FakeClock())
        self.assertTrue(bucket.peek()[0])
        bucket.try_acquire()
        bucket.try_acquire()
        self.assertFalse(bucket.peek()[0])
        bucket.reset()
        self.assertEqual(bucket.tokens, 2.0)


class PolicyTests(unittest.TestCase):
    def test_tier_raises_limit(self):
        gw = gateway()
        gw.set_client_tier("vip", "pro")
        self.assertEqual(sum(gw.check("vip").allowed for _ in range(30)), 30)
        self.assertEqual(gw.tier_for("vip"), "pro")

    def test_unknown_tier_rejected(self):
        with self.assertRaises(ValidationError):
            gateway().set_client_tier("a", "platinum")

    def test_blocklist_denies_with_403(self):
        gw = gateway()
        gw.block("bad")
        decision = gw.check("bad")
        self.assertFalse(decision.allowed)
        self.assertEqual(decision.status, 403)
        self.assertEqual(decision.limited_by, "blocklist")
        gw.unblock("bad")
        self.assertTrue(gw.check("bad").allowed)

    def test_allowlist_bypasses_limiters(self):
        gw = gateway()
        gw.allow("internal")
        self.assertEqual(sum(gw.check("internal").allowed for _ in range(20)), 20)

    def test_reset_client_restores_allowance(self):
        gw = gateway()
        for _ in range(3):
            gw.check("a")
        self.assertFalse(gw.check("a").allowed)
        self.assertTrue(gw.reset_client("a"))
        self.assertTrue(gw.check("a").allowed)

    def test_empty_client_id_rejected(self):
        with self.assertRaises(ValidationError):
            gateway().check("  ")

    def test_limit_from_dict_validation(self):
        self.assertEqual(ClientLimit.from_dict({"burst_capacity": 5}).burst_capacity, 5)
        with self.assertRaises(ValidationError):
            ClientLimit.from_dict({"nope": 1})
        with self.assertRaises(ValidationError):
            ClientLimit(burst_capacity=0)

    def test_metrics_and_pagination(self):
        gw = gateway()
        for name in ("a", "b", "c"):
            gw.check(name)
        gw.check("a")
        gw.check("a")
        gw.check("a")  # denied
        metrics = gw.metrics()
        self.assertEqual(metrics["allowed"], 5)
        self.assertEqual(metrics["denied"], 1)
        self.assertEqual(metrics["denied_by"], {"token-bucket": 1})
        page = gw.list_clients(limit=2, offset=0)
        self.assertEqual(page["total"], 3)
        self.assertEqual(len(page["items"]), 2)
        self.assertEqual(len(gw.list_clients(limit=2, offset=2)["items"]), 1)


class ConfigTests(unittest.TestCase):
    def test_settings_from_env(self):
        settings = Settings.from_env({
            "RLG_PORT": "9090", "RLG_BURST_CAPACITY": "7",
            "RLG_ALLOWLIST": "a, b", "RLG_BLOCKLIST": "c"})
        self.assertEqual(settings.port, 9090)
        self.assertEqual(settings.allowlist, ("a", "b"))
        self.assertEqual(settings.default_limit().burst_capacity, 7)

    def test_settings_reject_bad_values(self):
        with self.assertRaises(ConfigError):
            Settings.from_env({"RLG_PORT": "not-a-port"})
        with self.assertRaises(ConfigError):
            Settings(port=70000)
        with self.assertRaises(ConfigError):
            Settings(allowlist=("a",), blocklist=("a",))


class StorageAndServiceTests(unittest.TestCase):
    def test_decision_audit_and_filters(self):
        repo = DecisionRepository(":memory:")
        service = GatewayService(gateway=gateway(), repository=repo)
        for _ in range(4):
            service.check("a")
        counts = repo.decision_counts()
        self.assertEqual(counts, {"allowed": 3, "denied": 1,
                                  "denied_by": {"token-bucket": 1}})
        page = repo.recent_decisions(limit=2, allowed=False)
        self.assertEqual(page["total"], 1)
        self.assertFalse(page["items"][0]["allowed"])

    def test_overrides_survive_restart_via_sqlite_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "gateway.db")
            first = GatewayService(gateway=gateway(),
                                   repository=DecisionRepository(path))
            first.set_client_tier("vip", "pro")
            first.set_list_membership("bad", blocklisted=True)
            second = GatewayService(gateway=gateway(),
                                    repository=DecisionRepository(path))
            self.assertEqual(second.gateway.tier_for("vip"), "pro")
            self.assertFalse(second.check("bad").allowed)

    def test_prune_decisions(self):
        repo = DecisionRepository(":memory:")
        service = GatewayService(gateway=gateway(), repository=repo)
        service.check("a")
        self.assertEqual(repo.prune_decisions(older_than_ts=9999999999), 1)
        self.assertEqual(repo.decision_counts()["allowed"], 0)


class ApiTests(unittest.TestCase):
    def setUp(self):
        self.service = GatewayService(
            gateway=gateway(), repository=DecisionRepository(":memory:"))

    def test_health_metrics_policies(self):
        for route in ("/health", "/metrics", "/policies"):
            status, _headers, body = handle_request(self.service, "GET", route)
            self.assertEqual(status, 200, route)
        self.assertEqual(
            handle_request(self.service, "GET", "/health")[2]["status"], "ok")
        policies = handle_request(self.service, "GET", "/policies")[2]
        self.assertIn("pro", policies["tiers"])

    def test_post_check_with_cost_and_peek(self):
        status, _h, body = handle_request(
            self.service, "POST", "/check", {}, {"client_id": "a", "cost": 2})
        self.assertEqual(status, 200)
        self.assertEqual(body["remaining"], 1)
        status, _h, body = handle_request(
            self.service, "GET", "/peek", {"X-Client-Id": "a"})
        self.assertEqual(body["remaining"], 0)

    def test_clients_pagination_and_admin_put_delete(self):
        handle_request(self.service, "GET", "/check", {"X-Client-Id": "a"})
        status, _h, body = handle_request(
            self.service, "GET", "/clients?limit=1&offset=0")
        self.assertEqual((status, body["total"]), (200, 1))
        status, _h, body = handle_request(
            self.service, "PUT", "/clients/a", {}, {"tier": "pro"})
        self.assertEqual(body["tier"], "pro")
        status, _h, body = handle_request(
            self.service, "PUT", "/clients/a", {},
            {"burst_capacity": 9, "refill_per_second": 3,
             "window_limit": 90, "window_seconds": 60})
        self.assertEqual(body["limit"]["burst_capacity"], 9)
        status, _h, body = handle_request(self.service, "DELETE", "/clients/a")
        self.assertEqual(status, 200)

    def test_decisions_endpoint_and_validation_errors(self):
        handle_request(self.service, "GET", "/check", {"X-Client-Id": "a"})
        status, _h, body = handle_request(
            self.service, "GET", "/decisions?allowed=true")
        self.assertEqual(body["total"], 1)
        status, _h, body = handle_request(
            self.service, "GET", "/clients?limit=0")
        self.assertEqual(status, 400)
        status, _h, body = handle_request(
            self.service, "PUT", "/clients/a", {}, {"tier": "nope"})
        self.assertEqual(status, 400)
        status, _h, body = handle_request(
            self.service, "GET", "/clients/ghost")
        self.assertEqual(status, 404)

    def test_cli_policies_and_check(self):
        self.assertEqual(cli_main(["policies"]), 0)
        self.assertEqual(cli_main(["check", "cli-client", "--repeat", "2"]), 0)


if __name__ == "__main__":
    unittest.main()
