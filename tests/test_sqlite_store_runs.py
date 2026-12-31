from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from src.models.listing import Listing
from src.storage.sqlite_store import SQLiteStore

BEFORE = "2026-12-01T00:00:00+00:00"


def _listing(listing_id: str, source: str = "a", available: bool = True) -> Listing:
    return Listing(
        source_site=source,
        source_listing_id=listing_id,
        source_url=f"https://example.test/{listing_id}",
        title=f"Listing {listing_id}",
        city="Delft",
        rent_price=1000,
        living_area_m2=50,
        rooms_total=2,
        bedrooms=None,
        available_from=None,
        raw_features={},
        is_available=available,
        listing_status="available" if available else "rented",
    )


class StoreRunsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.store = SQLiteStore(Path(self.tmp.name) / "test.db")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _rows(self) -> list[tuple[str, str, str, str]]:
        with self.store._connect() as connection:
            rows = connection.execute(
                "SELECT source_site, run_at, status, details FROM source_runs ORDER BY id"
            ).fetchall()
        return [tuple(row) for row in rows]

    def test_prune_keeps_latest_and_last_good_per_source(self) -> None:
        w = self.store.write_source_run
        # Source a: old ok, old error, old blocked, old ok2 (last good), old error (latest).
        w("a", "2026-10-01T00:00:00+00:00", "ok", "a-ok1")
        w("a", "2026-10-02T00:00:00+00:00", "error", "a-err1")
        w("a", "2026-10-03T00:00:00+00:00", "blocked", "a-blk")
        w("a", "2026-10-04T00:00:00+00:00", "ok", "a-ok2")
        w("a", "2026-10-05T00:00:00+00:00", "error", "a-err2")
        # Source b: old ok, old skipped-ish ok, then latest old ok.
        w("b", "2026-10-01T00:00:00+00:00", "ok", "b-ok1")
        w("b", "2026-10-02T00:00:00+00:00", "ok", "b-ok2")
        # Source c: a single old error and no good row; it is the latest, so it is kept.
        w("c", "2026-10-02T00:00:00+00:00", "error", "c-err2")
        # Source d: old ok then recent rows, which are never touched.
        w("d", "2026-10-01T00:00:00+00:00", "ok", "d-ok1")
        w("d", "2026-12-10T00:00:00+00:00", "error", "d-err")
        w("d", "2026-12-11T00:00:00+00:00", "ok", "d-ok2")

        # Source e: old ok, then a multi-row old failure streak; all of it is kept.
        w("e", "2026-10-01T00:00:00+00:00", "ok", "e-ok")
        w("e", "2026-10-02T00:00:00+00:00", "error", "e-err")
        w("e", "2026-10-03T00:00:00+00:00", "blocked", "e-blk")

        streaks_before = self.store.get_failure_streaks()
        deleted = self.store.prune_source_runs(before=BEFORE)
        streaks_after = self.store.get_failure_streaks()

        remaining = {row[3] for row in self._rows()}
        self.assertEqual(
            remaining,
            {"a-ok2", "a-err2", "b-ok2", "c-err2", "d-err", "d-ok2", "e-ok", "e-err", "e-blk"},
        )
        # d-ok1 is old and not latest/last good (d-ok2 is the last good), so it goes.
        self.assertEqual(deleted, 14 - 9)
        self.assertEqual(streaks_before, streaks_after)
        self.assertEqual(len(streaks_after["e"]), 2)
        self.assertEqual(
            streaks_after["a"], [("2026-10-05T00:00:00+00:00", "error", "a-err2")]
        )

    def test_prune_with_nothing_old_deletes_nothing(self) -> None:
        self.store.write_source_run("a", "2026-12-10T00:00:00+00:00", "ok", "x")
        self.assertEqual(self.store.prune_source_runs(before=BEFORE), 0)
        self.assertEqual(len(self._rows()), 1)

    def test_streaks_carry_details(self) -> None:
        self.store.write_source_run("a", "2026-10-01T00:00:00+00:00", "ok", "fine")
        self.store.write_source_run("a", "2026-10-02T00:00:00+00:00", "blocked", "blocked: status=403")
        self.store.write_source_run("a", "2026-10-03T00:00:00+00:00", "error", "boom")
        self.assertEqual(
            self.store.get_failure_streaks()["a"],
            [
                ("2026-10-02T00:00:00+00:00", "blocked", "blocked: status=403"),
                ("2026-10-03T00:00:00+00:00", "error", "boom"),
            ],
        )

    def test_index_exists(self) -> None:
        with self.store._connect() as connection:
            names = {row["name"] for row in connection.execute("PRAGMA index_list('source_runs')")}
        self.assertIn("idx_source_runs_site_id", names)

    def test_touch_listings_only_recent_available_of_source(self) -> None:
        old, recent = "2026-12-01T00:00:00+00:00", "2026-12-20T00:00:00+00:00"
        for lid, source, available, seen in [
            ("old", "a", True, old),
            ("recent", "a", True, recent),
            ("gone", "a", False, recent),
            ("other", "b", True, recent),
        ]:
            self.store.upsert_listing(_listing(lid, source, available))
            with self.store._connect() as connection:
                connection.execute(
                    "UPDATE listings SET last_seen_at = ?, last_changed_at = ? "
                    "WHERE source_site = ? AND source_listing_id = ?",
                    (seen, seen, source, lid),
                )
        now = "2026-12-21T00:00:00+00:00"
        touched = self.store.touch_listings("a", since="2026-12-15T00:00:00+00:00", now=now)
        self.assertEqual(touched, 1)
        with self.store._connect() as connection:
            rows = {
                row["source_listing_id"]: (row["last_seen_at"], row["last_changed_at"])
                for row in connection.execute(
                    "SELECT source_listing_id, last_seen_at, last_changed_at FROM listings"
                )
            }
        self.assertEqual(rows["recent"], (now, recent))
        self.assertEqual(rows["old"], (old, old))
        self.assertEqual(rows["gone"], (recent, recent))
        self.assertEqual(rows["other"], (recent, recent))

    def test_touch_listings_exclude_ids(self) -> None:
        recent = "2026-12-20T00:00:00+00:00"
        for lid in ("x", "y"):
            self.store.upsert_listing(_listing(lid, "a", True))
            with self.store._connect() as connection:
                connection.execute(
                    "UPDATE listings SET last_seen_at = ? WHERE source_listing_id = ?", (recent, lid)
                )
        now = "2026-12-21T00:00:00+00:00"
        touched = self.store.touch_listings("a", since=recent, now=now, exclude_ids=["x"])
        self.assertEqual(touched, 1)
        with self.store._connect() as connection:
            rows = {r["source_listing_id"]: r["last_seen_at"] for r in connection.execute(
                "SELECT source_listing_id, last_seen_at FROM listings")}
        self.assertEqual(rows, {"x": recent, "y": now})

    def test_known_listing_ids(self) -> None:
        self.store.upsert_listing(_listing("1", "a", True))
        self.store.upsert_listing(_listing("2", "a", False))
        self.store.upsert_listing(_listing("3", "b", True))
        self.assertEqual(self.store.known_listing_ids("a"), {"1", "2"})
        self.assertEqual(self.store.known_listing_ids("zzz"), set())


if __name__ == "__main__":
    unittest.main()
