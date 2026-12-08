"""Rate limiting, scheduled limits and usage counting."""
import unittest
from datetime import datetime
from unittest.mock import patch

from trawler import bandwidth


class RateLimiterTests(unittest.TestCase):
    def test_unlimited_never_sleeps(self):
        limiter = bandwidth.RateLimiter(0)
        with patch("trawler.bandwidth.time.sleep") as sleep:
            limiter.consume(10_000_000)
        sleep.assert_not_called()

    def test_exceeding_the_budget_sleeps(self):
        limiter = bandwidth.RateLimiter(1000)
        with patch("trawler.bandwidth.time.sleep") as sleep:
            limiter.consume(1500)
        sleep.assert_called_once()
        self.assertAlmostEqual(sleep.call_args[0][0], 0.5, delta=0.05)

    def test_set_rate(self):
        limiter = bandwidth.RateLimiter(0)
        limiter.set_rate(2048)
        self.assertEqual(limiter.rate, 2048)
        limiter.set_rate(-5)
        self.assertEqual(limiter.rate, 0)


class UsageMeterTests(unittest.TestCase):
    def test_take_resets(self):
        meter = bandwidth.UsageMeter()
        meter.add(100)
        meter.add(50)
        self.assertEqual(meter.peek(), 150)
        self.assertEqual(meter.take(), 150)
        self.assertEqual(meter.take(), 0)


class ScheduleTests(unittest.TestCase):
    def at(self, hour, minute=0):
        return datetime(2026, 1, 1, hour, minute).time()

    def test_overnight_window(self):
        self.assertTrue(bandwidth.is_night(self.at(23), self.at(22), self.at(6)))
        self.assertTrue(bandwidth.is_night(self.at(2), self.at(22), self.at(6)))
        self.assertFalse(bandwidth.is_night(self.at(12), self.at(22), self.at(6)))

    def test_daytime_window(self):
        self.assertTrue(bandwidth.is_night(self.at(10), self.at(9), self.at(17)))
        self.assertFalse(bandwidth.is_night(self.at(18), self.at(9), self.at(17)))

    def test_equal_start_and_end_means_no_window(self):
        self.assertFalse(bandwidth.is_night(self.at(10), self.at(9), self.at(9)))

    def test_effective_limit(self):
        self.assertEqual(
            bandwidth.effective_limit_kb({"speed_limit_enabled": True, "speed_limit_kb": 500}), 500
        )
        self.assertEqual(
            bandwidth.effective_limit_kb({"speed_limit_enabled": False, "speed_limit_kb": 500}), 0
        )
        scheduled = {
            "speed_limit_enabled": True, "schedule_enabled": True,
            "day_limit_kb": 1000, "night_limit_kb": 5000,
            "night_start": "22:00", "night_end": "06:00",
        }
        self.assertEqual(bandwidth.effective_limit_kb(scheduled, datetime(2026, 1, 1, 23)), 5000)
        self.assertEqual(bandwidth.effective_limit_kb(scheduled, datetime(2026, 1, 1, 12)), 1000)

    def test_parse_clock(self):
        parsed = bandwidth.parse_clock("07:30")
        self.assertEqual((parsed.hour, parsed.minute), (7, 30))


if __name__ == "__main__":
    unittest.main()
