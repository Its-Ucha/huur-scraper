from __future__ import annotations

import datetime as dt
import tempfile
import unittest
from pathlib import Path

from src.notify.dispatch import dispatch, stale_window
from src.notify.discord_notifier import build_listing_embed
from src.storage.sqlite_store import SQLiteStore
from tests.helpers import RecordingNotifier, make_listing, make_match


def _fields(embed) -> dict[str, str]:
    return {field.name: field.value for field in embed.fields}


class ListingHistoryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.db_path = Path(self.tmp.name) / "test.db"
        self.store = SQLiteStore(self.db_path)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def events(self, ref: str = "alpha:1"):
        return [
            (row["kind"], row["old_value"], row["new_value"])
            for row in self.store.get_listing_events(ref)
        ]

    def test_new_listing_writes_no_event(self) -> None:
        self.store.upsert_listing(make_listing())
        self.assertEqual(self.events(), [])

    def test_rent_change_writes_rent_event(self) -> None:
        self.store.upsert_listing(make_listing(rent_price=2300))
        self.store.upsert_listing(make_listing(rent_price=2150))
        self.assertEqual(self.events(), [("rent", "2300", "2150")])

    def test_area_change_writes_area_event(self) -> None:
        self.store.upsert_listing(make_listing(living_area_m2=50))
        self.store.upsert_listing(make_listing(living_area_m2=55))
        self.assertEqual(self.events(), [("area", "50", "55")])

    def test_availability_flip_writes_events(self) -> None:
        self.store.upsert_listing(make_listing())
        self.store.upsert_listing(make_listing(is_available=False))
        self.store.upsert_listing(make_listing(is_available=True))
        events = self.events()
        self.assertEqual([kind for kind, _, _ in events], ["unavailable", "available"])

    def test_repeat_upsert_without_change_writes_nothing(self) -> None:
        self.store.upsert_listing(make_listing())
        self.store.upsert_listing(make_listing())
        self.store.upsert_listing(make_listing())
        self.assertEqual(self.events(), [])

    def test_other_listing_events_are_separate(self) -> None:
        self.store.upsert_listing(make_listing(source_listing_id="1", rent_price=2300))
        self.store.upsert_listing(make_listing(source_listing_id="2", rent_price=1000))
        self.store.upsert_listing(make_listing(source_listing_id="1", rent_price=2150))
        self.assertEqual(self.events("alpha:2"), [])

    def test_previous_rents_returns_latest_old_rent(self) -> None:
        self.store.upsert_listing(make_listing(rent_price=2300))
        self.store.upsert_listing(make_listing(rent_price=2150))
        self.store.upsert_listing(make_listing(source_listing_id="2", rent_price=1000))
        self.store.upsert_listing(make_listing(rent_price=2000))
        self.assertEqual(self.store.previous_rents(["alpha:1", "alpha:2"]), {"alpha:1": 2150})
        self.assertEqual(self.store.previous_rents([]), {})

    def test_existing_database_gets_events_table(self) -> None:
        with self.store._connect() as connection:
            connection.execute("DROP TABLE listing_events")
        reopened = SQLiteStore(self.db_path)
        reopened.upsert_listing(make_listing(rent_price=2300))
        reopened.upsert_listing(make_listing(rent_price=2150))
        self.assertEqual(len(reopened.get_listing_events("alpha:1")), 1)

    def test_dispatch_fills_previous_rent(self) -> None:
        profile = self.store.create_profile(
            owner_user_id=42,
            channel_id=100,
            max_rent_eur=3000,
            min_size_m2=40,
            preferred_bedrooms=2,
            allow_close_match=True,
            municipalities=("delft",),
        )
        self.store.upsert_listing(make_listing(rent_price=2300))
        self.store.upsert_listing(make_listing(rent_price=2150))
        notifier = RecordingNotifier()
        dispatch(self.store, [profile], notifier, dt.datetime.now(tz=dt.timezone.utc), stale_window(10))
        rents = {listing.rent_price: listing.previous_rent for _, listing, _ in notifier.listings}
        self.assertEqual(rents[2150], 2300)
        # Same ref, so the superseded row carries it too; the embed hides an equal value.
        self.assertEqual(rents[2300], 2300)

    def test_listing_embed_shows_previous_rent(self) -> None:
        listing = make_listing(rent_price=2150)
        listing.previous_rent = 2300
        self.assertIn("was €2300", _fields(build_listing_embed(listing, make_match()))["Price"])

    def test_listing_embed_without_previous_rent_unchanged(self) -> None:
        listing = make_listing(rent_price=2150)
        self.assertEqual(_fields(build_listing_embed(listing, make_match()))["Price"], "€2150")
        listing.previous_rent = 2150
        self.assertEqual(_fields(build_listing_embed(listing, make_match()))["Price"], "€2150")


if __name__ == "__main__":
    unittest.main()
