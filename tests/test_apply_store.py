from __future__ import annotations

import sqlite3
import tempfile
import threading
import unittest
from pathlib import Path

from src.apply.crypto import SecretBox
from src.apply.models import (
    CANCELLED,
    FAILED,
    QUEUED,
    SUBMITTED,
    SUBMITTING,
    SUBMISSION_UNKNOWN,
    Applicant,
    SiteAccount,
)
from src.storage.apply_store import ApplyStore, InvalidTransitionError
from src.storage.sqlite_store import SQLiteStore


class ApplyStoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.db_path = Path(self.tmp.name) / "test.db"
        self.store = SQLiteStore(self.db_path)
        self.apply = ApplyStore(self.store, SecretBox.from_key(SecretBox.generate_key()))

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_busy_timeout_is_explicit(self) -> None:
        with self.store._connect() as c:
            self.assertEqual(c.execute("PRAGMA busy_timeout").fetchone()[0], 10000)

    def test_applicant_stored_encrypted(self) -> None:
        self.apply.save_applicant(1, Applicant(full_name="Zoë Brühl"))
        raw = sqlite3.connect(self.db_path).execute("SELECT data_encrypted FROM applicants").fetchone()[0]
        self.assertNotIn("Brühl".encode(), raw)
        self.assertEqual(self.apply.get_applicant(1).full_name, "Zoë Brühl")

    def test_changed_key_reads_as_missing(self) -> None:
        self.apply.save_applicant(1, Applicant(full_name="Zoë"))
        self.apply.save_account(1, SiteAccount("smtp", "me@gmail.com", "pw"))
        other = ApplyStore(self.store, SecretBox.from_key(SecretBox.generate_key()))
        with self.assertLogs("src.storage.apply_store", level="WARNING") as logs:
            self.assertIsNone(other.get_applicant(1))
            self.assertIsNone(other.get_account(1, "smtp"))
        self.assertNotIn("Zoë", "".join(logs.output))
        self.assertNotIn("me@gmail.com", "".join(logs.output))

    def test_account_roundtrip_and_session(self) -> None:
        self.apply.save_account(1, SiteAccount("smtp", "me@gmail.com", "pw", "smtp.gmail.com", 587))
        self.apply.save_account(1, SiteAccount("wobeco", "u", "p"))
        self.assertEqual(self.apply.account_sites(1), {"smtp", "wobeco"})
        got = self.apply.get_account(1, "smtp")
        self.assertEqual((got.username, got.password, got.host, got.port, got.session),
                         ("me@gmail.com", "pw", "smtp.gmail.com", 587, None))
        self.apply.save_session(1, "wobeco", {"cookie": "abc"})
        self.assertEqual(self.apply.get_account(1, "wobeco").session, {"cookie": "abc"})
        self.apply.save_session(1, "wobeco", None)
        self.assertIsNone(self.apply.get_account(1, "wobeco").session)
        self.apply.delete_account(1, "smtp")
        self.assertIsNone(self.apply.get_account(1, "smtp"))
        self.assertEqual(self.apply.account_sites(1), {"wobeco"})

    def test_delete_applicant_data(self) -> None:
        self.apply.save_applicant(1, Applicant(full_name="A"))
        self.apply.save_account(1, SiteAccount("smtp", "u", "p"))
        self.apply.delete_applicant_data(1)
        self.assertIsNone(self.apply.get_applicant(1))
        self.assertEqual(self.apply.account_sites(1), set())

    def test_double_create_returns_existing(self) -> None:
        first, created = self.apply.create_application(1, "alpha:1", "k", "email", 555)
        second, created_again = self.apply.create_application(1, "alpha:1", "k", "email", 556)
        self.assertTrue(created)
        self.assertFalse(created_again)
        self.assertEqual((second.id, second.state, second.alert_message_id), (first.id, QUEUED, 555))

    def test_concurrent_create_makes_one_row(self) -> None:
        results = []

        def tap() -> None:
            results.append(self.apply.create_application(1, "alpha:1", "k", "email", 1))

        threads = [threading.Thread(target=tap) for _ in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(len(results), 8)
        self.assertEqual(sum(1 for _, created in results if created), 1)
        self.assertEqual(len({app.id for app, _ in results}), 1)

    def test_failed_application_reopens_on_new_tap(self) -> None:
        app, _ = self.apply.create_application(1, "alpha:1", "k", "email", 555)
        self.apply.transition(app.id, FAILED, detail="boom")
        again, created = self.apply.create_application(1, "alpha:1", "k2", "email", 556)
        self.assertEqual((again.id, again.state, again.detail, created), (app.id, QUEUED, "", True))
        self.assertEqual((again.dedupe_key, again.alert_message_id), ("k2", 556))
        self.assertEqual(self.apply.list_events(app.id)[-1][:2], (FAILED, QUEUED))

    def test_invalid_transition_raises(self) -> None:
        app, _ = self.apply.create_application(1, "alpha:1", "k", "email", None)
        with self.assertRaises(InvalidTransitionError):
            self.apply.transition(app.id, SUBMITTED)

    def test_unclear_send_cannot_be_cancelled_or_reopened_by_a_tap(self) -> None:
        app, _ = self.apply.create_application(1, "alpha:1", "k", "email", 555)
        self.apply.transition(app.id, SUBMITTING)
        self.apply.transition(app.id, SUBMISSION_UNKNOWN)
        with self.assertRaises(InvalidTransitionError):
            self.apply.transition(app.id, CANCELLED)
        again, created = self.apply.create_application(1, "alpha:1", "k", "email", 556)
        self.assertEqual((again.id, again.state, created), (app.id, SUBMISSION_UNKNOWN, False))

    def test_submitted_sets_timestamp_and_events(self) -> None:
        app, _ = self.apply.create_application(1, "alpha:1", "k", "email", None)
        self.apply.transition(app.id, SUBMITTING, note="go")
        done = self.apply.transition(app.id, SUBMITTED, detail="sent")
        self.assertIsNotNone(done.submitted_at)
        self.assertEqual(done.detail, "sent")
        self.assertEqual(
            self.apply.list_events(app.id),
            [("", QUEUED, "created"), (QUEUED, SUBMITTING, "go"), (SUBMITTING, SUBMITTED, "")],
        )

    def test_list_applications_newest_first(self) -> None:
        a, _ = self.apply.create_application(1, "alpha:1", "k", "email", None)
        b, _ = self.apply.create_application(1, "alpha:2", "k", "email", None)
        self.apply.create_application(2, "alpha:3", "k", "email", None)
        self.apply.transition(a.id, SUBMITTING)
        self.assertEqual([x.id for x in self.apply.list_applications(1)], [a.id, b.id])
        self.assertEqual(len(self.apply.list_applications(1, limit=1)), 1)

    def test_reconcile_marks_inflight_unknown_and_returns_queued(self) -> None:
        a, _ = self.apply.create_application(1, "alpha:1", "k", "email", None)
        b, _ = self.apply.create_application(1, "alpha:2", "k", "email", None)
        self.apply.transition(a.id, SUBMITTING)
        unknown, queued = self.apply.reconcile_on_start()
        self.assertEqual(([u.id for u in unknown], [q.id for q in queued]), ([a.id], [b.id]))
        self.assertEqual(self.apply.get_application(a.id).state, SUBMISSION_UNKNOWN)
        self.assertEqual(
            self.apply.list_events(a.id)[-1], (SUBMITTING, SUBMISSION_UNKNOWN, "bot restarted during submit")
        )

    def test_delete_profile_removes_applicant_and_accounts_keeps_applications(self) -> None:
        profile = self.store.create_profile(
            owner_user_id=42, channel_id=100, max_rent_eur=1000, min_size_m2=40,
            preferred_bedrooms=2, allow_close_match=True, municipalities=("delft",),
        )
        self.apply.save_applicant(profile.id, Applicant(full_name="A"))
        self.apply.save_account(profile.id, SiteAccount("smtp", "u", "p"))
        app, _ = self.apply.create_application(profile.id, "alpha:1", "k", "email", None)
        self.store.delete_profile(profile.id)
        self.assertIsNone(self.apply.get_applicant(profile.id))
        self.assertIsNone(self.apply.get_account(profile.id, "smtp"))
        self.assertEqual(self.apply.get_application(app.id).id, app.id)


if __name__ == "__main__":
    unittest.main()
