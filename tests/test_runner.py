from __future__ import annotations

import copy
import datetime as dt
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src.scrapers.base import NotModifiedError, SourceBlockedError
from src.scrapers.runner import reenable_source, run_all_sources, source_block_states
from src.scrapers.scope import SearchScope
from src.storage.sqlite_store import SQLiteStore
from tests.helpers import RecordingNotifier, make_listing, make_settings


REGISTRY = """
sources:
  - name: alpha
    mode: SCRAPE
    min_interval_seconds: 60
    max_retries: 0
    auto_disable_on_block: true
  - name: beta
    mode: SCRAPE
    min_interval_seconds: 60
    max_retries: 0
    auto_disable_on_block: true
  - name: delta
    mode: SCRAPE
    min_interval_seconds: 1200
    max_retries: 0
    auto_disable_on_block: true
  - name: gamma
    mode: ALERT_INGEST
    min_interval_seconds: 60
    max_retries: 0
    auto_disable_on_block: true
"""


def returning(listings):
    class _Scraper:
        def __init__(self, settings, scope=None) -> None:
            pass

        def search(self, max_retries: int = 0):
            return [copy.deepcopy(listing) for listing in listings]

    return _Scraper


def raising(error: Exception):
    class _Scraper:
        def __init__(self, settings, scope=None) -> None:
            pass

        def search(self, max_retries: int = 0):
            raise error

    return _Scraper


class RunnerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        root = Path(self.tmp.name)
        self.registry = root / "sources.yaml"
        self.registry.write_text(REGISTRY, encoding="utf-8")
        self.store = SQLiteStore(root / "test.db")
        self.settings = make_settings()
        self.notifier = RecordingNotifier()
        self.match = make_listing(source_site="alpha", source_listing_id="m1")
        self.non_match = make_listing(source_site="alpha", source_listing_id="n1", rent_price=3000)
        self.factories = {
            "alpha": returning([self.match, self.non_match]),
            "beta": returning([]),
            "delta": returning([]),
        }
        # Each run is ten minutes after the previous one, like the bot's scheduler.
        self.clock = dt.datetime(2026, 10, 8, 12, 0, tzinfo=dt.timezone.utc)
        clock_patch = patch("src.scrapers.runner._now", lambda: self.clock.isoformat())
        clock_patch.start()
        self.addCleanup(clock_patch.stop)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def run_once(self, selected=None, scope=None):
        self.clock += dt.timedelta(minutes=10)
        return run_all_sources(
            settings=self.settings,
            store=self.store,
            source_factories=self.factories,
            registry_file=self.registry,
            notifier=self.notifier,
            selected_sources=selected,
            scope=scope,
        )

    def result(self, summary, name):
        return next(r for r in summary.results if r.name == name)

    def test_stores_every_listing_and_counts_changes(self) -> None:
        first = self.run_once()
        alpha = self.result(first, "alpha")
        self.assertEqual((alpha.status, alpha.listings, alpha.changed), ("ok", 2, 2))
        self.assertEqual(alpha.details, "listings=2,changed=2")
        self.assertEqual(len(self.store.get_recent_listings(10)), 2)
        self.assertEqual(self.notifier.listings, [])
        self.assertEqual(first.alerted, 0)

        second = self.run_once()
        self.assertEqual(self.result(second, "alpha").changed, 0)
        self.assertEqual(self.notifier.ops, [])

    def test_scope_is_passed_to_scrapers(self) -> None:
        seen = []

        class _Scraper:
            def __init__(self, settings, scope=None) -> None:
                seen.append(scope)

            def search(self, max_retries: int = 0):
                return []

        self.factories = {"alpha": _Scraper, "beta": _Scraper}
        scope = SearchScope(frozenset({"delft"}))
        self.run_once(selected={"alpha", "beta"}, scope=scope)
        self.assertEqual(seen, [scope, scope])

    def test_policy_skipped_and_unselected_sources_not_in_summary(self) -> None:
        summary = self.run_once(selected={"alpha"})
        self.assertEqual([r.name for r in summary.results], ["alpha"])
        all_sources = self.run_once()
        self.assertEqual(sorted(r.name for r in all_sources.results), ["alpha", "beta", "delta"])

    def test_missing_adapter_is_error_result_without_ops(self) -> None:
        del self.factories["beta"]
        summary = self.run_once()
        beta = self.result(summary, "beta")
        self.assertEqual((beta.status, beta.details), ("error", "no scraper adapter"))
        self.assertEqual(self.notifier.ops, [])

    def test_blocked_source_notifies_once_until_recovered(self) -> None:
        self.factories["beta"] = raising(SourceBlockedError("limited", 429, retry_after=900))
        self.assertEqual(self.result(self.run_once(), "beta").status, "blocked")  # 12:10, until 12:25
        self.assertEqual(self.result(self.run_once(), "beta").status, "skipped")  # 12:20
        self.assertEqual(self.result(self.run_once(), "beta").status, "blocked")  # 12:30
        self.assertEqual(
            self.notifier.ops,
            ["[SOURCE_BLOCKED] beta - rate limited, cooling down until 12:25 UTC"],
        )

        self.factories["beta"] = returning([])
        self.clock += dt.timedelta(hours=3)
        self.run_once()
        self.run_once()
        self.assertEqual(self.notifier.ops[1:], ["[SOURCE_RECOVERED] beta"])

    def test_403_notifies_with_forbidden_text(self) -> None:
        self.factories["beta"] = raising(SourceBlockedError("403", 403))
        self.run_once()
        self.assertEqual(self.notifier.ops, ["[SOURCE_BLOCKED] beta - 403 forbidden"])
        latest = {row["source_site"]: row["details"] for row in self.store.get_latest_source_runs()}
        self.assertEqual(latest["beta"], "blocked: status=403")

    def test_error_source_notifies_after_failing_45_minutes_until_recovered(self) -> None:
        self.factories["beta"] = raising(RuntimeError("boom"))
        summary = self.run_once()
        beta = self.result(summary, "beta")
        self.assertEqual((beta.status, beta.details), ("error", "boom"))

        for _ in range(4):  # failing for 40 minutes
            self.run_once()
        self.assertEqual(self.notifier.ops, [])

        self.run_once()  # 50 minutes
        self.run_once()
        self.assertEqual(self.notifier.ops, ["[SOURCE_ERROR] beta - boom"])

        self.factories["beta"] = returning([])
        self.run_once()
        self.assertEqual(self.notifier.ops[-1], "[SOURCE_RECOVERED] beta")

    def test_short_outage_stays_quiet(self) -> None:
        self.factories["beta"] = raising(RuntimeError("timed out"))
        for _ in range(3):  # failing for 20 minutes
            self.run_once()
        self.factories["beta"] = returning([])
        self.run_once()
        self.assertEqual(self.notifier.ops, [])

    def test_single_error_then_ok_stays_quiet(self) -> None:
        self.factories["beta"] = raising(RuntimeError("timed out"))
        self.run_once()
        self.factories["beta"] = returning([])
        self.run_once()
        self.assertEqual(self.notifier.ops, [])

    def test_error_after_block_recovers_with_one_message(self) -> None:
        self.factories["beta"] = raising(SourceBlockedError("403", 403))
        self.run_once()
        self.factories["beta"] = raising(RuntimeError("boom"))
        self.run_once()
        self.factories["beta"] = returning([])
        self.run_once()
        self.assertEqual(len(self.notifier.ops), 2)
        self.assertTrue(self.notifier.ops[0].startswith("[SOURCE_BLOCKED] beta"))
        self.assertEqual(self.notifier.ops[1], "[SOURCE_RECOVERED] beta")

    def test_error_then_blocked_notifies_block_immediately(self) -> None:
        self.factories["beta"] = raising(RuntimeError("boom"))
        self.run_once()
        self.factories["beta"] = raising(SourceBlockedError("403", 403))
        self.run_once()
        self.assertEqual(len(self.notifier.ops), 1)
        self.assertTrue(self.notifier.ops[0].startswith("[SOURCE_BLOCKED] beta"))

    def test_source_waits_for_min_interval(self) -> None:
        calls = []

        class _Scraper:
            def __init__(self, settings, scope=None) -> None:
                pass

            def search(self, max_retries: int = 0):
                calls.append(1)
                return []

        self.factories["delta"] = _Scraper
        self.assertEqual(self.result(self.run_once(), "delta").status, "ok")
        waiting = self.result(self.run_once(), "delta")  # 10 of 20 minutes
        self.assertEqual((waiting.status, waiting.details), ("skipped", "next run in 10 min"))
        self.assertEqual(self.result(self.run_once(), "delta").status, "ok")
        self.assertEqual(len(calls), 2)
        # Waiting writes no source_runs row, so the last real attempt stays visible.
        latest = {row["source_site"]: row["status"] for row in self.store.get_latest_source_runs()}
        self.assertEqual(latest["delta"], "ok")

    def test_min_interval_counts_failed_attempts_and_manual_runs(self) -> None:
        self.factories["delta"] = raising(SourceBlockedError("403", 403))
        self.run_once(selected={"delta"})
        self.assertEqual(self.result(self.run_once(selected={"delta"}), "delta").status, "skipped")

    def test_min_interval_has_grace_for_scrape_duration(self) -> None:
        self.run_once()
        self.clock += dt.timedelta(minutes=9, seconds=30)  # next cycle 19.5 min later
        self.assertEqual(self.result(self.run_once(), "delta").status, "ok")

    def test_first_ever_ok_run_does_not_send_recovered(self) -> None:
        self.run_once()
        self.assertEqual(self.notifier.ops, [])

    def count_rows(self, name):
        with self.store._connect() as connection:
            return connection.execute(
                "SELECT COUNT(*) FROM source_runs WHERE source_site = ?", (name,)
            ).fetchone()[0]

    def test_two_403s_disable_source_and_post_once(self) -> None:
        calls = []
        blocked = raising(SourceBlockedError("403", 403))

        class _Counting(blocked):
            def search(self, max_retries: int = 0):
                calls.append(1)
                return super().search(max_retries)

        self.factories["beta"] = _Counting
        self.run_once()
        self.assertEqual(self.notifier.ops, ["[SOURCE_BLOCKED] beta - 403 forbidden"])
        second = self.result(self.run_once(), "beta")
        self.assertEqual((second.status, second.details), ("blocked", "blocked: status=403; action=disabled"))
        self.assertEqual(self.store.get_state("source_disabled:beta"), "1")
        self.assertEqual(
            self.notifier.ops,
            [
                "[SOURCE_BLOCKED] beta - 403 forbidden",
                "[SOURCE_DISABLED] beta after two 403s; re-enable with /source-enable",
            ],
        )
        rows = self.count_rows("beta")
        third = self.result(self.run_once(), "beta")
        self.assertEqual((third.status, third.details), ("skipped", "disabled (403)"))
        self.assertEqual(len(calls), 2)
        self.assertEqual(self.count_rows("beta"), rows)
        self.assertEqual(len(self.notifier.ops), 2)

    def test_403_without_auto_disable_never_disables(self) -> None:
        self.registry.write_text(
            REGISTRY.replace(
                "name: beta\n    mode: SCRAPE\n    min_interval_seconds: 60\n    max_retries: 0\n    auto_disable_on_block: true",
                "name: beta\n    mode: SCRAPE\n    min_interval_seconds: 60\n    max_retries: 0\n    auto_disable_on_block: false",
            ),
            encoding="utf-8",
        )
        self.factories["beta"] = raising(SourceBlockedError("403", 403))
        for _ in range(4):
            result = self.result(self.run_once(), "beta")
            self.assertEqual((result.status, result.details), ("blocked", "blocked: status=403"))
        self.assertIsNone(self.store.get_state("source_disabled:beta"))
        self.assertEqual(self.notifier.ops, ["[SOURCE_BLOCKED] beta - 403 forbidden"])

    def test_429_cools_down_with_retry_after_then_resumes(self) -> None:
        self.factories["beta"] = raising(SourceBlockedError("limited", 429, retry_after=1800))
        first = self.result(self.run_once(), "beta")  # 12:10, until 12:40
        until = (self.clock + dt.timedelta(seconds=1800)).isoformat()
        self.assertEqual((first.status, first.details), ("blocked", f"blocked: status=429; cooldown_until={until}"))
        self.assertEqual(self.store.get_state("source_cooldown_until:beta"), until)
        self.assertEqual(
            self.notifier.ops, ["[SOURCE_BLOCKED] beta - rate limited, cooling down until 12:40 UTC"]
        )
        rows = self.count_rows("beta")
        for _ in range(2):  # 12:20, 12:30
            skipped = self.result(self.run_once(), "beta")
            self.assertEqual((skipped.status, skipped.details), ("skipped", "cooling down until 12:40 UTC"))
        self.assertEqual(self.count_rows("beta"), rows)

        self.factories["beta"] = returning([])
        self.assertEqual(self.result(self.run_once(), "beta").status, "ok")  # 12:40
        self.assertEqual(self.notifier.ops[1:], ["[SOURCE_RECOVERED] beta"])

    def test_429_without_header_doubles(self) -> None:
        self.factories["beta"] = raising(SourceBlockedError("limited", 429))
        self.run_once()  # 12:10
        self.assertEqual(
            self.store.get_state("source_cooldown_until:beta"),
            (self.clock + dt.timedelta(seconds=3600)).isoformat(),
        )
        for _ in range(5):  # 12:20 .. 13:00 still cooling
            self.assertEqual(self.result(self.run_once(), "beta").status, "skipped")
        self.assertEqual(self.result(self.run_once(), "beta").status, "blocked")  # 13:10
        self.assertEqual(
            self.store.get_state("source_cooldown_until:beta"),
            (self.clock + dt.timedelta(seconds=7200)).isoformat(),
        )
        self.assertEqual(len(self.notifier.ops), 1)

    def test_enabled_at_resets_403_count(self) -> None:
        self.factories["beta"] = raising(SourceBlockedError("403", 403))
        self.run_once()
        self.run_once()
        self.assertEqual(self.store.get_state("source_disabled:beta"), "1")
        self.store.set_state("source_disabled:beta", "0")
        self.store.set_state("source_enabled_at:beta", self.clock.isoformat())
        result = self.result(self.run_once(), "beta")
        self.assertEqual((result.status, result.details), ("blocked", "blocked: status=403"))
        self.assertEqual(self.store.get_state("source_disabled:beta"), "0")
        result = self.result(self.run_once(), "beta")
        self.assertEqual(result.details, "blocked: status=403; action=disabled")

    def test_night_interval_skips_until_two_hours(self) -> None:
        self.clock = dt.datetime(2026, 10, 8, 22, 0, tzinfo=dt.timezone.utc)  # 00:00 local
        self.assertEqual(self.result(self.run_once(), "beta").status, "ok")  # 22:10
        self.clock += dt.timedelta(minutes=20)
        waiting = self.result(self.run_once(), "beta")  # 22:40 = 00:40 local, 30 min after
        self.assertEqual((waiting.status, waiting.details), ("skipped", "next run in 90 min"))

    def test_day_interval_unchanged_after_night_rule(self) -> None:
        self.assertEqual(self.result(self.run_once(), "beta").status, "ok")
        self.assertEqual(self.result(self.run_once(), "beta").status, "ok")

    def test_skipped_row_written_only_on_change(self) -> None:
        for _ in range(3):
            self.run_once()
        self.assertEqual(self.count_rows("gamma"), 1)

    def test_daily_prune_runs_once(self) -> None:
        with patch.object(self.store, "prune_source_runs", wraps=self.store.prune_source_runs) as prune:
            self.run_once()
            self.run_once()
            self.assertEqual(prune.call_count, 1)
            self.assertEqual(
                prune.call_args.args[0],
                (self.clock - dt.timedelta(minutes=10) - dt.timedelta(days=30)).isoformat(),
            )
            self.clock += dt.timedelta(hours=25)
            self.run_once()
            self.assertEqual(prune.call_count, 2)

    def test_prune_failure_does_not_stop_scraping(self) -> None:
        with patch.object(self.store, "prune_source_runs", side_effect=RuntimeError("db")):
            summary = self.run_once()
        self.assertEqual(self.result(summary, "alpha").status, "ok")

    def early_stopper(self, seen: dict, pages):
        """A stops_early scraper: `pages` is a list of listing batches, read until one adds nothing new."""
        clock = self

        class _Scraper:
            stops_early = True
            known_ids = frozenset()
            full_read = True
            partial = False

            def __init__(self, settings, scope=None) -> None:
                pass

            def search(self, max_retries: int = 0):
                seen["full_read"] = self.full_read
                seen["known_ids"] = self.known_ids
                self.partial = False
                out = []
                for index, page in enumerate(pages):
                    out.extend(
                        make_listing(
                            source_site="alpha",
                            source_listing_id=i,
                            last_seen_at=clock.clock.isoformat(),
                        )
                        for i in page
                    )
                    if not self.full_read and all(i in self.known_ids for i in page):
                        self.partial = index < len(pages) - 1
                        break
                return out

        return _Scraper

    def test_full_read_at_written_after_full_read(self) -> None:
        seen: dict = {}
        self.factories["alpha"] = self.early_stopper(seen, [["a"], ["b"]])
        self.run_once(selected={"alpha"})
        self.assertTrue(seen["full_read"])
        self.assertEqual(self.store.get_state("source_full_read_at:alpha"), self.clock.isoformat())

    def test_full_read_at_written_for_plain_sources_too(self) -> None:
        self.run_once(selected={"beta"})
        self.assertEqual(self.store.get_state("source_full_read_at:beta"), self.clock.isoformat())

    def test_capped_vastgoed_full_read_is_stamped(self) -> None:
        from src.scrapers.sites.vastgoed_nederland import VastgoedNederlandScraper
        from tests.test_vastgoed_nederland import numbered

        reads: list[bool] = []

        class Capped(VastgoedNederlandScraper):
            source_name = "alpha"
            max_pages = full_read_max_pages = 2

            def fetch_soup(self, path, *, max_retries, params=None):
                reads.append(self.full_read)
                return numbered(len(reads), pages=5)  # more pages than the cap allows

        self.factories["alpha"] = Capped
        self.run_once(selected={"alpha"})
        self.assertEqual(reads, [True, True])  # first run is a full read, cut at the page cap
        self.assertEqual(self.store.get_state("source_full_read_at:alpha"), self.clock.isoformat())
        reads.clear()
        self.run_once(selected={"alpha"})
        self.assertEqual(reads[0], False)  # the stamp makes the next run a normal one

    def test_full_read_at_not_written_on_block(self) -> None:
        self.factories["alpha"] = raising(SourceBlockedError("403", 403))
        self.run_once(selected={"alpha"})
        self.assertIsNone(self.store.get_state("source_full_read_at:alpha"))

    def test_partial_read_touches_listings_and_marks_details(self) -> None:
        seen: dict = {}
        self.factories["alpha"] = self.early_stopper(seen, [["a"], ["b"]])
        self.run_once(selected={"alpha"})  # 12:10 full read stores a and b
        full_read_at = self.store.get_state("source_full_read_at:alpha")
        self.factories["alpha"] = self.early_stopper(seen, [["a"], ["b"]])
        summary = self.run_once(selected={"alpha"})  # 12:20 stops after page 1, which only has a
        self.assertFalse(seen["full_read"])
        self.assertEqual(seen["known_ids"], frozenset({"a", "b"}))
        result = self.result(summary, "alpha")
        self.assertEqual(result.details, "listings=1,changed=0,partial=1")
        self.assertEqual(self.store.get_state("source_full_read_at:alpha"), full_read_at)
        since = (self.clock - dt.timedelta(minutes=5)).isoformat()
        candidates = {listing.source_listing_id for _key, listing in self.store.get_dispatch_candidates(since)}
        self.assertEqual(candidates, {"a", "b"})  # b was on an unread page and stays dispatchable

    def test_non_full_run_reading_every_page_is_not_a_full_read(self) -> None:
        seen: dict = {}
        self.factories["alpha"] = self.early_stopper(seen, [["a"], ["b"]])
        self.run_once(selected={"alpha"})  # 12:10 full read stores a and b
        full_read_at = self.store.get_state("source_full_read_at:alpha")
        # Every page is new, so the scraper reads to its page cap and never sets partial.
        self.factories["alpha"] = self.early_stopper(seen, [["c"], ["d"]])
        with patch.object(self.store, "touch_listings", wraps=self.store.touch_listings) as touch:
            summary = self.run_once(selected={"alpha"})
        self.assertFalse(seen["full_read"])
        self.assertEqual(self.result(summary, "alpha").details, "listings=2,changed=2,partial=1")
        self.assertEqual(self.store.get_state("source_full_read_at:alpha"), full_read_at)
        self.assertEqual(touch.call_args.kwargs["since"], full_read_at)
        self.assertEqual(set(touch.call_args.kwargs["exclude_ids"]), {"c", "d"})
        since = (self.clock - dt.timedelta(minutes=5)).isoformat()
        candidates = {listing.source_listing_id for _key, listing in self.store.get_dispatch_candidates(since)}
        self.assertEqual(candidates, {"a", "b", "c", "d"})

    def test_full_read_that_reports_partial_is_not_stamped(self) -> None:
        seen: dict = {}

        class _Partial(self.early_stopper(seen, [["a"]])):
            def search(self, max_retries: int = 0):
                out = super().search(max_retries)
                self.partial = True
                return out

        self.factories["alpha"] = _Partial
        summary = self.run_once(selected={"alpha"})
        self.assertTrue(seen["full_read"])
        self.assertIsNone(self.store.get_state("source_full_read_at:alpha"))
        self.assertTrue(self.result(summary, "alpha").details.endswith(",partial=1"))

    def test_full_read_due_after_six_hours(self) -> None:
        seen: dict = {}
        self.factories["alpha"] = self.early_stopper(seen, [["a"], ["b"]])
        self.run_once(selected={"alpha"})
        self.clock += dt.timedelta(hours=5, minutes=40)
        self.run_once(selected={"alpha"})  # 5h50 after the full read
        self.assertFalse(seen["full_read"])
        self.clock += dt.timedelta(minutes=20)
        self.run_once(selected={"alpha"})  # 6h20 after
        self.assertTrue(seen["full_read"])

    def test_unparsable_full_read_at_means_full_read(self) -> None:
        seen: dict = {}
        self.store.set_state("source_full_read_at:alpha", "garbage")
        self.factories["alpha"] = self.early_stopper(seen, [["a"]])
        self.run_once(selected={"alpha"})
        self.assertTrue(seen["full_read"])

    def make_conditional(self, name: str) -> None:
        marker = f"name: {name}\n    mode: SCRAPE\n"
        self.assertIn(marker, REGISTRY)
        self.registry.write_text(REGISTRY.replace(marker, marker + "    conditional: true\n"), encoding="utf-8")

    def validating(self, calls: list, error: Exception | None = None):
        class _Scraper:
            validators = None

            def __init__(self, settings, scope=None) -> None:
                pass

            def search(self, max_retries: int = 0):
                calls.append(None if self.validators is None else dict(self.validators))
                if error is not None:
                    raise error
                self.validators["u"] = {"etag": '"new"'}
                return [make_listing(source_site="alpha", source_listing_id="c1")]

        return _Scraper

    def test_conditional_source_gets_and_saves_validators(self) -> None:
        self.make_conditional("alpha")
        calls: list = []
        self.factories["alpha"] = self.validating(calls)
        self.store.set_state("source_validators:alpha", '{"u": {"etag": "\\"old\\""}}')
        self.run_once(selected={"alpha"})
        self.assertEqual(calls, [{"u": {"etag": '"old"'}}])
        self.assertEqual(json.loads(self.store.get_state("source_validators:alpha")), {"u": {"etag": '"new"'}})

    def test_non_conditional_source_has_no_validators(self) -> None:
        calls: list = []
        self.factories["alpha"] = self.validating(calls)
        self.run_once(selected={"alpha"})
        self.assertEqual(calls, [None])
        self.assertIsNone(self.store.get_state("source_validators:alpha"))

    def test_garbage_validators_state_starts_empty(self) -> None:
        self.make_conditional("alpha")
        for garbage in ("not json", "[1, 2]", '"x"'):
            calls: list = []
            self.factories["alpha"] = self.validating(calls)
            self.store.set_state("source_validators:alpha", garbage)
            result = self.result(self.run_once(selected={"alpha"}), "alpha")
            self.assertEqual(result.status, "ok")
            self.assertEqual(calls, [{}])

    def test_not_modified_run_records_ok_and_touches(self) -> None:
        self.make_conditional("alpha")
        self.factories["alpha"] = self.validating([])
        self.run_once(selected={"alpha"})
        full_read_at = self.store.get_state("source_full_read_at:alpha")
        self.factories["alpha"] = self.validating([], NotModifiedError())
        with patch.object(self.store, "touch_listings", wraps=self.store.touch_listings) as touch:
            result = self.result(self.run_once(selected={"alpha"}), "alpha")
        self.assertEqual(
            (result.status, result.listings, result.changed, result.details),
            ("ok", 0, 0, "listings=0,changed=0,not_modified=1"),
        )
        touch.assert_called_once_with("alpha", since=full_read_at, now=self.clock.isoformat(), exclude_ids=())
        self.assertEqual(self.store.get_state("source_full_read_at:alpha"), full_read_at)
        latest = {row["source_site"]: row for row in self.store.get_latest_source_runs()}
        self.assertEqual(latest["alpha"]["details"], "listings=0,changed=0,not_modified=1")

    def test_not_modified_without_full_read_skips_touch(self) -> None:
        self.make_conditional("alpha")
        self.factories["alpha"] = self.validating([], NotModifiedError())
        with patch.object(self.store, "touch_listings") as touch:
            result = self.result(self.run_once(selected={"alpha"}), "alpha")
        self.assertEqual(result.details, "listings=0,changed=0,not_modified=1")
        touch.assert_not_called()
        self.assertIsNone(self.store.get_state("source_full_read_at:alpha"))

    def test_not_modified_sends_recovered_after_announced_failure(self) -> None:
        self.make_conditional("alpha")
        self.factories["alpha"] = raising(SourceBlockedError("403", 403))
        self.run_once(selected={"alpha"})
        self.factories["alpha"] = self.validating([], NotModifiedError())
        self.run_once(selected={"alpha"})
        self.assertEqual(
            self.notifier.ops, ["[SOURCE_BLOCKED] alpha - 403 forbidden", "[SOURCE_RECOVERED] alpha"]
        )

    def test_first_block_after_enable_announces_429(self) -> None:
        self.factories["beta"] = raising(SourceBlockedError("limited", 429, retry_after=900))
        self.run_once()  # 12:10 blocked, cools down to 12:25
        self.assertEqual(len(self.notifier.ops), 1)
        self.store.set_state("source_cooldown_until:beta", "")
        self.store.set_state("source_enabled_at:beta", (self.clock + dt.timedelta(minutes=1)).isoformat())
        self.clock += dt.timedelta(minutes=5)
        self.run_once()
        self.assertEqual(len(self.notifier.ops), 2)
        self.assertTrue(self.notifier.ops[1].startswith("[SOURCE_BLOCKED] beta - rate limited"))

    def test_first_block_after_enable_announces_403(self) -> None:
        self.factories["beta"] = raising(SourceBlockedError("403", 403))
        self.run_once()
        self.run_once()  # disabled
        self.store.set_state("source_disabled:beta", "0")
        self.store.set_state("source_enabled_at:beta", (self.clock + dt.timedelta(minutes=1)).isoformat())
        self.clock += dt.timedelta(minutes=5)
        self.run_once()
        self.assertEqual(self.notifier.ops[-1], "[SOURCE_BLOCKED] beta - 403 forbidden")
        self.assertEqual(len(self.notifier.ops), 3)

    def test_error_streak_after_enable_is_announced_once(self) -> None:
        self.factories["beta"] = raising(SourceBlockedError("403", 403))
        self.run_once()
        self.run_once()  # disabled
        reenable_source(self.store, "beta", self.clock)
        self.factories["beta"] = raising(RuntimeError("boom"))
        for _ in range(8):  # errors for 80 minutes, announced once 45 minutes in
            self.run_once()
        errors = [op for op in self.notifier.ops if op.startswith("[SOURCE_ERROR]")]
        self.assertEqual(errors, ["[SOURCE_ERROR] beta - boom"])

    def test_error_after_enable_not_announced_before_45_minutes(self) -> None:
        self.factories["beta"] = raising(SourceBlockedError("403", 403))
        self.run_once()
        self.run_once()
        reenable_source(self.store, "beta", self.clock)
        self.factories["beta"] = raising(RuntimeError("boom"))
        for _ in range(4):  # 10..40 minutes after enable
            self.run_once()
        self.assertFalse([op for op in self.notifier.ops if op.startswith("[SOURCE_ERROR]")])

    def test_partial_run_does_not_touch_changed_listing_old_row(self) -> None:
        seen: dict = {}
        self.factories["alpha"] = self.early_stopper(seen, [["a"], ["b"]])
        self.run_once(selected={"alpha"})  # full read stores a and b at the default price
        clock = self

        class _Changed(self.early_stopper(seen, [["a"], ["b"]])):
            def search(self, max_retries: int = 0):
                self.partial = True
                return [
                    make_listing(
                        source_site="alpha", source_listing_id="a", rent_price=1234,
                        last_seen_at=clock.clock.isoformat(),
                    )
                ]

        self.factories["alpha"] = _Changed
        with patch.object(self.store, "touch_listings", wraps=self.store.touch_listings) as touch:
            self.run_once(selected={"alpha"})
        self.assertEqual(set(touch.call_args.kwargs["exclude_ids"]), {"a"})
        with self.store._connect() as connection:
            seen = {
                (row["source_listing_id"], row["rent_price"]): row["last_seen_at"]
                for row in connection.execute("SELECT * FROM listings")
            }
        touched_at = self.clock.isoformat()
        self.assertNotEqual(seen[("a", self.match.rent_price)], touched_at)  # old-price row stays stale
        self.assertEqual(seen[("b", self.match.rent_price)], touched_at)  # unread page is touched

    def test_validators_saved_after_upsert(self) -> None:
        self.make_conditional("alpha")
        self.factories["alpha"] = self.validating([])
        order: list[str] = []
        real_set, real_upsert = self.store.set_state, self.store.upsert_listing
        with patch.object(self.store, "upsert_listing", side_effect=lambda l: (order.append("upsert"), real_upsert(l))[1]), \
                patch.object(self.store, "set_state", side_effect=lambda k, v: (order.append(k), real_set(k, v))[1]):
            self.run_once(selected={"alpha"})
        self.assertLess(order.index("upsert"), order.index("source_validators:alpha"))

    def test_reenable_source_clears_block_state(self) -> None:
        self.store.set_state("source_disabled:beta", "1")
        self.store.set_state("source_cooldown_until:beta", "2099-01-01T00:00:00+00:00")
        now = dt.datetime(2026, 10, 8, 12, 0, tzinfo=dt.timezone.utc)
        reenable_source(self.store, "beta", now)
        self.assertEqual(self.store.get_state("source_disabled:beta"), "0")
        self.assertEqual(self.store.get_state("source_cooldown_until:beta"), "")
        self.assertEqual(self.store.get_state("source_enabled_at:beta"), now.isoformat())
        self.assertEqual(source_block_states(self.store, ["beta"], now), {})

    def test_naive_cooldown_value_means_no_cooldown(self) -> None:
        self.store.set_state("source_cooldown_until:beta", "2026-10-08T23:00:00")
        self.assertEqual(self.result(self.run_once(), "beta").status, "ok")
        states = source_block_states(
            self.store, ["beta"], dt.datetime(2026, 10, 8, 12, 0, tzinfo=dt.timezone.utc)
        )
        self.assertEqual(states, {})

    def test_naive_full_read_value_means_full_read(self) -> None:
        seen: dict = {}
        self.store.set_state("source_full_read_at:alpha", "2026-10-08T12:05:00")
        self.factories["alpha"] = self.early_stopper(seen, [["a"]])
        self.run_once(selected={"alpha"})
        self.assertTrue(seen["full_read"])

    def test_source_block_states_lists_only_affected(self) -> None:
        self.store.set_state("source_disabled:alpha", "1")
        self.store.set_state(
            "source_cooldown_until:beta", dt.datetime(2026, 10, 8, 14, 5, tzinfo=dt.timezone.utc).isoformat()
        )
        self.store.set_state(
            "source_cooldown_until:delta", dt.datetime(2026, 10, 8, 10, 0, tzinfo=dt.timezone.utc).isoformat()
        )
        states = source_block_states(
            self.store, ["alpha", "beta", "delta", "gamma"], dt.datetime(2026, 10, 8, 12, 0, tzinfo=dt.timezone.utc)
        )
        self.assertEqual(states, {"alpha": "disabled (403)", "beta": "cooling down until 14:05 UTC"})


if __name__ == "__main__":
    unittest.main()
