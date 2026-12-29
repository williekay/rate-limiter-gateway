import unittest
from rate_limiter_gateway import RateLimiterGateway, ClientLimit
from rate_limiter_gateway.api import handle_request
class FakeClock:
    def __init__(self): self.now=0.0
    def __call__(self): return self.now
    def advance(self,s): self.now+=s

def gateway(clock, **kw):
    defaults = dict(burst_capacity=3, refill_per_second=1,
                    window_limit=100, window_seconds=60)
    defaults.update(kw)
    return RateLimiterGateway(default_limit=ClientLimit(**defaults), clock=clock)

class GatewayTests(unittest.TestCase):
    def test_burst_allowed_then_429(self):
        gw = gateway(FakeClock())
        results = [gw.check("a") for _ in range(5)]
        self.assertEqual([d.status for d in results], [200, 200, 200, 429, 429])
        self.assertEqual(results[-1].limited_by, "token-bucket")
        self.assertIn("Retry-After", results[-1].headers())

    def test_clients_are_isolated(self):
        gw = gateway(FakeClock())
        for _ in range(3): gw.check("a")
        self.assertFalse(gw.check("a").allowed)
        self.assertTrue(gw.check("b").allowed)

    def test_sliding_window_is_a_hard_cap(self):
        clock = FakeClock()
        gw = gateway(clock, burst_capacity=1000, refill_per_second=1000,
                     window_limit=5, window_seconds=60)
        results = [gw.check("a") for _ in range(7)]
        self.assertEqual(sum(d.allowed for d in results), 5)
        self.assertEqual(results[-1].limited_by, "sliding-window")
        clock.advance(61)
        self.assertTrue(gw.check("a").allowed)

    def test_per_client_limit_override(self):
        gw = gateway(FakeClock())
        gw.set_client_limit("vip", ClientLimit(
            burst_capacity=50, refill_per_second=50,
            window_limit=1000, window_seconds=60))
        self.assertEqual(sum(gw.check("vip").allowed for _ in range(10)), 10)
        self.assertEqual(sum(gw.check("a").allowed for _ in range(10)), 3)

    def test_counts_tracked(self):
        gw = gateway(FakeClock())
        for _ in range(5): gw.check("a")
        self.assertEqual((gw.allowed_count, gw.denied_count), (3, 2))

    def test_api_layer(self):
        gw = gateway(FakeClock())
        status, headers, body = handle_request(gw, "GET", "/check",
                                               {"X-Client-Id": "a"})
        self.assertEqual(status, 200)
        self.assertTrue(body["allowed"])
        self.assertEqual(handle_request(gw, "GET", "/check", {})[0], 400)
        self.assertEqual(handle_request(gw, "GET", "/nope",
                                        {"X-Client-Id": "a"})[0], 404)
        for _ in range(3): handle_request(gw, "GET", "/check", {"X-Client-Id": "a"})
        status, headers, body = handle_request(gw, "GET", "/check",
                                               {"X-Client-Id": "a"})
        self.assertEqual(status, 429)
        self.assertIn("Retry-After", headers)

if __name__ == "__main__":
    unittest.main()
