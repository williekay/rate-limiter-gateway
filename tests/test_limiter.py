import unittest
from rate_limiter_gateway import TokenBucket, SlidingWindow

class FakeClock:
    def __init__(self): self.now = 0.0
    def __call__(self): return self.now
    def advance(self, seconds): self.now += seconds

class TokenBucketTests(unittest.TestCase):
    def test_burst_up_to_capacity_then_denied(self):
        clock = FakeClock()
        bucket = TokenBucket(capacity=3, refill_per_second=1, clock=clock)
        self.assertEqual([bucket.try_acquire()[0] for _ in range(4)],
                         [True, True, True, False])

    def test_refill_over_time(self):
        clock = FakeClock()
        bucket = TokenBucket(capacity=2, refill_per_second=1, clock=clock)
        bucket.try_acquire(); bucket.try_acquire()
        self.assertFalse(bucket.try_acquire()[0])
        clock.advance(1.0)
        self.assertTrue(bucket.try_acquire()[0])

    def test_tokens_never_exceed_capacity(self):
        clock = FakeClock()
        bucket = TokenBucket(capacity=2, refill_per_second=10, clock=clock)
        clock.advance(100)
        self.assertEqual(bucket.tokens, 2.0)

    def test_retry_after_is_time_to_next_token(self):
        clock = FakeClock()
        bucket = TokenBucket(capacity=1, refill_per_second=2, clock=clock)
        bucket.try_acquire()
        allowed, _, retry = bucket.try_acquire()
        self.assertFalse(allowed)
        self.assertAlmostEqual(retry, 0.5)

class SlidingWindowTests(unittest.TestCase):
    def test_limit_enforced(self):
        clock = FakeClock()
        window = SlidingWindow(limit=3, window_seconds=60, clock=clock)
        self.assertEqual([window.try_acquire()[0] for _ in range(4)],
                         [True, True, True, False])

    def test_hits_expire_individually(self):
        clock = FakeClock()
        window = SlidingWindow(limit=2, window_seconds=10, clock=clock)
        window.try_acquire()          # t=0
        clock.advance(5); window.try_acquire()   # t=5
        clock.advance(6)              # t=11, first hit expired, second has not
        self.assertTrue(window.try_acquire()[0])
        self.assertFalse(window.try_acquire()[0])

    def test_retry_after_points_at_oldest_hit_expiry(self):
        clock = FakeClock()
        window = SlidingWindow(limit=1, window_seconds=30, clock=clock)
        window.try_acquire()
        clock.advance(10)
        allowed, _, retry = window.try_acquire()
        self.assertFalse(allowed)
        self.assertAlmostEqual(retry, 20.0)

if __name__ == "__main__":
    unittest.main()
