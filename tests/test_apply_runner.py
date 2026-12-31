from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from src.apply.crypto import SecretBox
from src.apply.models import (
    AWAITING_USER,
    CANCELLED,
    FAILED,
    QUEUED,
    SUBMITTED,
    SUBMITTING,
    SUBMISSION_UNKNOWN,
    Applicant,
    ApplyResult,
    SiteAccount,
)
from src.apply.runner import run_application
from src.storage.apply_store import ApplyStore
from src.storage.sqlite_store import SQLiteStore
from tests.apply_fakes import FakeAdapter, FakeService
from tests.helpers import make_listing, make_settings


class RunnerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.store = SQLiteStore(Path(self.tmp.name) / "test.db")
        self.apply = ApplyStore(self.store, SecretBox.from_key(SecretBox.generate_key()))
        self.profile = self.store.create_profile(
            owner_user_id=42, channel_id=100, max_rent_eur=1000, min_size_m2=40,
            preferred_bedrooms=2, allow_close_match=True, municipalities=("delft",),
        )
        self.store.upsert_listing(make_listing())
        self.apply.save_applicant(self.profile.id, Applicant(full_name="Test Person"))
        self.app = self.apply.create_application(self.profile.id, "alpha:1", "k", "fake", None)[0]

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def run_with(self, adapter, settings=None, available=True, app=None, **service_kwargs):
        self.service = FakeService(adapter, available=available, **service_kwargs)
        return run_application(
            (app or self.app).id,
            store=self.store, apply_store=self.apply, service=self.service,
            settings=settings or make_settings(),
        )

    def final_state(self) -> str:
        return self.apply.get_application(self.app.id).state

    def test_missing_application(self) -> None:
        adapter = FakeAdapter(make_settings())
        self.service = FakeService(adapter)
        result = run_application(999, store=self.store, apply_store=self.apply,
                                 service=self.service, settings=make_settings())
        self.assertEqual(result, ApplyResult(FAILED, "Application not found"))
        self.assertEqual(self.service.outcomes, [])

    def test_not_queued_is_a_no_op(self) -> None:
        self.apply.transition(self.app.id, CANCELLED)
        adapter = FakeAdapter(make_settings())
        self.assertEqual(self.run_with(adapter), ApplyResult(CANCELLED, "Not queued"))
        self.assertEqual(adapter.calls, 0)
        self.assertEqual(self.service.outcomes, [])

    def test_listing_gone_fails_without_calling_adapter(self) -> None:
        self.app = self.apply.create_application(self.profile.id, "alpha:missing", "k", "fake", None)[0]
        adapter = FakeAdapter(make_settings(), behaviour="ok")
        self.assertEqual(self.run_with(adapter), ApplyResult(FAILED, "Listing no longer stored"))
        self.assertEqual(adapter.calls, 0)
        self.assertEqual(self.service.outcomes, [])

    def test_profile_missing_fails(self) -> None:
        app = self.apply.create_application(999, "alpha:1", "k", "fake", None)[0]
        adapter = FakeAdapter(make_settings())
        result = self.run_with(adapter, app=app)
        self.assertEqual(result, ApplyResult(FAILED, "Applying isn't available for this site right now"))
        self.assertEqual(adapter.calls, 0)
        self.assertEqual(self.service.outcomes, [])

    def test_unavailable_fails(self) -> None:
        adapter = FakeAdapter(make_settings())
        result = self.run_with(adapter, available=False)
        self.assertEqual(result, ApplyResult(FAILED, "Applying isn't available for this site right now"))
        self.assertEqual(adapter.calls, 0)
        self.assertEqual(self.service.outcomes, [])

    def test_no_applicant_awaits_user(self) -> None:
        self.apply.delete_applicant_data(self.profile.id)
        adapter = FakeAdapter(make_settings())
        result = self.run_with(adapter)
        self.assertEqual(result.state, AWAITING_USER)
        self.assertTrue(result.detail.startswith("Fill in with /applicant"))
        self.assertEqual(adapter.calls, 0)
        self.assertEqual(self.service.outcomes, [])

    def test_missing_fields_await_user(self) -> None:
        self.apply.save_applicant(self.profile.id, Applicant(email="a@b.nl"))
        result = self.run_with(FakeAdapter(make_settings()))
        self.assertEqual(result, ApplyResult(AWAITING_USER, "Fill in with /applicant: full_name"))

    def test_missing_account_awaits_user(self) -> None:
        adapter = FakeAdapter(make_settings(), account_site="wobeco")
        result = self.run_with(adapter)
        self.assertEqual(result, ApplyResult(AWAITING_USER, "Link your wobeco account with /accounts"))
        self.assertEqual(adapter.calls, 0)
        self.assertEqual(self.service.outcomes, [])

    def test_account_present_proceeds(self) -> None:
        self.apply.save_account(self.profile.id, SiteAccount("wobeco", "u", "p"))
        result = self.run_with(FakeAdapter(make_settings(), account_site="wobeco"))
        self.assertEqual(result.state, SUBMITTED)

    def test_needs_user_before_checkpoint(self) -> None:
        result = self.run_with(FakeAdapter(make_settings(), behaviour="needs_user"))
        self.assertEqual(result, ApplyResult(AWAITING_USER, "Log in again"))
        self.assertEqual(self.final_state(), AWAITING_USER)

    def test_apply_failed_before_checkpoint(self) -> None:
        result = self.run_with(FakeAdapter(make_settings(), behaviour="fail_before"))
        self.assertEqual(result, ApplyResult(FAILED, "Form rejected"))

    def test_unexpected_error_before_checkpoint(self) -> None:
        adapter = FakeAdapter(make_settings())
        adapter.apply = lambda ctx: (_ for _ in ()).throw(RuntimeError("a@b.nl"))
        result = self.run_with(adapter)
        self.assertEqual(result, ApplyResult(FAILED, "Unexpected error (RuntimeError)"))
        self.assertNotIn("a@b.nl", self.apply.get_application(self.app.id).detail)

    def test_exception_after_checkpoint_is_unknown_and_not_retried(self) -> None:
        adapter = FakeAdapter(make_settings(), behaviour="fail_after")
        result = self.run_with(adapter)
        self.assertEqual(result.state, SUBMISSION_UNKNOWN)
        self.assertEqual(result.detail, "May or may not have been sent; check the site")
        self.assertEqual(adapter.calls, 1)
        states = [e[1] for e in self.apply.list_events(self.app.id)]
        self.assertEqual(states[-2:], [SUBMITTING, SUBMISSION_UNKNOWN])

    def test_dry_run_cancels_with_preview(self) -> None:
        result = self.run_with(FakeAdapter(make_settings(), behaviour="ok"),
                               settings=make_settings(apply_dry_run=True))
        self.assertEqual((result.state, result.detail), (CANCELLED, "Dry run: nothing was sent"))
        self.assertIsNotNone(result.preview)
        self.assertEqual(self.final_state(), CANCELLED)

    def test_success_submits(self) -> None:
        result = self.run_with(FakeAdapter(make_settings(), behaviour="ok"))
        self.assertEqual(result, ApplyResult(SUBMITTED, "Sent"))
        self.assertEqual(self.final_state(), SUBMITTED)

    def test_return_without_checkpoint_fails(self) -> None:
        result = self.run_with(FakeAdapter(make_settings(), behaviour="no_checkpoint"))
        self.assertEqual(result, ApplyResult(FAILED, "Adapter returned without submitting"))

    def test_outcome_reported_to_service(self) -> None:
        self.run_with(FakeAdapter(make_settings(), behaviour="fail_before"))
        self.assertEqual(self.service.outcomes, [("alpha", FAILED)])

    def test_early_exit_never_auto_disables(self) -> None:
        result = self.run_with(FakeAdapter(make_settings()), available=False, auto_disable=True)
        self.assertFalse(result.auto_disabled)

    def test_adapter_outcomes_after_running_are_reported(self) -> None:
        for behaviour, state in (("needs_user", AWAITING_USER), ("fail_after", SUBMISSION_UNKNOWN),
                                 ("no_checkpoint", FAILED), ("ok", SUBMITTED)):
            with self.subTest(behaviour=behaviour):
                self.setUp()
                self.run_with(FakeAdapter(make_settings(), behaviour=behaviour))
                self.assertEqual(self.service.outcomes, [("alpha", state)])

    def test_auto_disabled_propagates(self) -> None:
        result = self.run_with(FakeAdapter(make_settings(), behaviour="fail_before"), auto_disable=True)
        self.assertTrue(result.auto_disabled)

    def test_log_line_has_no_details(self) -> None:
        with self.assertLogs("src.apply.runner", level="INFO") as logs:
            self.run_with(FakeAdapter(make_settings(), behaviour="ok"))
        line = logs.output[0]
        self.assertIn("application_id=", line)
        self.assertIn("state=submitted", line)
        self.assertNotIn("Test Person", line)


if __name__ == "__main__":
    unittest.main()
