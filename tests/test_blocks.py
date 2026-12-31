from __future__ import annotations

import datetime as dt
import unittest

from src.scrapers.blocks import block_status, cooldown_seconds, parse_retry_after, trailing_count


class BlocksTests(unittest.TestCase):
    def test_retry_after_seconds_and_date(self):
        now = dt.datetime(2026, 12, 31, 12, 0, tzinfo=dt.timezone.utc)
        self.assertEqual(parse_retry_after("120", now), 120)
        self.assertEqual(parse_retry_after(" 120 ", now), 120)
        self.assertEqual(parse_retry_after("Thu, 31 Dec 2026 12:30:00 GMT", now), 1800)
        self.assertEqual(parse_retry_after("Thu, 31 Dec 2026 12:30:00", now), 1800)
        for bad in (None, "", "soon", "Thu, 31 Dec 2026 11:00:00 GMT", "-5", "0", "--5", "\u00b2", "9" * 5000):
            self.assertIsNone(parse_retry_after(bad, now))

    def test_cooldown_clamps_and_doubles(self):
        self.assertEqual(cooldown_seconds(None, 1), 3600)
        self.assertEqual(cooldown_seconds(None, 2), 7200)
        self.assertEqual(cooldown_seconds(None, 10), 86400)
        self.assertEqual(cooldown_seconds(None, 0), 3600)
        self.assertEqual(cooldown_seconds(60, 1), 900)
        self.assertEqual(cooldown_seconds(10**9, 1), 86400)
        self.assertEqual(cooldown_seconds(1800, 3), 1800)

    def test_trailing_count_ignores_old_format_and_respects_since(self):
        streak = [("t1", "blocked", "blocked: Blocked with status 403 for x"),
                  ("t2", "blocked", "blocked: status=403"),
                  ("t3", "blocked", "blocked: status=403")]
        self.assertEqual(trailing_count(streak, 403, None), 2)
        self.assertEqual(trailing_count(streak, 403, "t2"), 1)
        self.assertEqual(trailing_count([*streak, ("t4", "error", "boom")], 403, None), 0)
        self.assertEqual(trailing_count([("t1", "blocked", "blocked: status=429; cooldown_until=x")], 403, None), 0)

    def test_block_status(self):
        self.assertEqual(block_status("blocked: status=403"), 403)
        self.assertEqual(block_status("blocked: status=403; action=disabled"), 403)
        self.assertEqual(block_status("blocked: status=429; cooldown_until=x"), 429)
        for bad in (None, "", "error: boom", "blocked: Blocked with status 403 for x"):
            self.assertIsNone(block_status(bad))

    def test_trailing_count_429(self):
        streak = [("t1", "ok", "listings=1"),
                  ("t2", "blocked", "blocked: status=429; cooldown_until=a"),
                  ("t3", "blocked", "blocked: status=429; cooldown_until=b")]
        self.assertEqual(trailing_count(streak, 429, None), 2)
        self.assertEqual(trailing_count(streak, 403, None), 0)
