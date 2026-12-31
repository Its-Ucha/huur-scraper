from __future__ import annotations

import datetime as dt
import unittest

from src.scrapers.quiet import effective_min_interval, is_quiet


class QuietTests(unittest.TestCase):
    def test_quiet_window_local_time_including_dst(self):
        utc = dt.timezone.utc
        self.assertTrue(is_quiet(dt.datetime(2026, 12, 31, 23, 30, tzinfo=utc)))
        self.assertFalse(is_quiet(dt.datetime(2026, 12, 31, 5, 0, tzinfo=utc)))
        self.assertTrue(is_quiet(dt.datetime(2026, 3, 29, 3, 30, tzinfo=utc)))
        self.assertFalse(is_quiet(dt.datetime(2026, 3, 29, 4, 0, tzinfo=utc)))
        self.assertTrue(is_quiet(dt.datetime(2026, 10, 25, 1, 30, tzinfo=utc)))
        self.assertEqual(effective_min_interval(900, dt.datetime(2026, 12, 31, 23, 30, tzinfo=utc)), 7200)
        self.assertEqual(effective_min_interval(10800, dt.datetime(2026, 12, 31, 23, 30, tzinfo=utc)), 10800)
        self.assertEqual(effective_min_interval(900, dt.datetime(2026, 12, 31, 12, 0, tzinfo=utc)), 900)

    def test_naive_datetime_is_rejected(self):
        with self.assertRaises(ValueError):
            is_quiet(dt.datetime(2026, 12, 31, 12, 0))
