from __future__ import annotations

import smtplib
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from src.apply.base import ApplyFailedError, NeedsUserError
from src.apply.crypto import SecretBox
from src.apply.factories import APPLY_FACTORIES
from src.apply.models import (
    AWAITING_USER,
    FAILED,
    SMTP_SITE,
    SUBMITTED,
    SUBMISSION_UNKNOWN,
    Applicant,
    SiteAccount,
)
from src.apply.runner import run_application
from src.apply.sites.email import (
    EmailAdapter,
    check_smtp_login,
    listing_placeholders,
    mask_preview,
    render_application_email,
)
from src.storage.apply_store import ApplyStore
from src.storage.sqlite_store import SQLiteStore
from tests.apply_fakes import FakeService
from tests.helpers import make_listing, make_settings

APPLICANT_ZOE = Applicant(
    full_name="Zoë Brühl",
    email="zoe@example.com",
    phone="0612345678",
    date_of_birth="1995-02-03",
    household_size=2,
    employment_type="Loondienst",
    employer="Acme BV",
    gross_monthly_income=4200,
    motivation="Beste verhuurder, graag bekijk ik {address} ({city}).",
    signature="Groet, Zoë",
)
ACCOUNT = SiteAccount(SMTP_SITE, "me@gmail.com", "app-password")


class RenderTests(unittest.TestCase):
    def render(self, listing=None, applicant=APPLICANT_ZOE, options=None):
        return render_application_email(
            listing or make_listing(), applicant, "me@gmail.com", options or {"to": "info@thres.nl"}
        )

    def test_unicode_and_address_fallback(self):
        listing = make_listing(title="Laan van Meerdervoort ë 1", raw_features={})
        msg = render_application_email(listing, APPLICANT_ZOE, "me@gmail.com", {"to": "info@thres.nl"})
        self.assertEqual(msg["Subject"], "Reactie op Laan van Meerdervoort ë 1")
        body = msg.get_content()
        self.assertIn("Naam: Zoë Brühl", body)
        self.assertIn("Bruto maandinkomen (huishouden): € 4200", body)
        self.assertEqual(msg["Reply-To"], "zoe@example.com")
        msg.as_bytes()  # must not raise

    def test_headers(self):
        msg = self.render()
        self.assertIn("me@gmail.com", msg["From"])
        self.assertEqual(msg["To"], "info@thres.nl")

    def test_motivation_placeholders_filled_unknown_blank(self):
        a = replace(APPLICANT_ZOE, motivation="Graag {address} voor {price} {nope}")
        body = render_application_email(
            make_listing(raw_features={"street": "Spui", "house_number": "1"}),
            a, "me@gmail.com", {"to": "x@y.nl"},
        ).get_content()
        self.assertIn("Graag Spui 1 voor €900 ", body)

    def test_custom_subject_filled(self):
        msg = self.render(options={"to": "x@y.nl", "subject": "Interesse in {address} {nope}"})
        self.assertEqual(msg["Subject"], "Interesse in Teststraat 1 ")

    def test_details_block_in_order_and_signature_last(self):
        body = self.render().get_content()
        labels = ["Woning:", "Advertentie:", "Naam:", "Telefoon:", "E-mail:", "Geboortedatum:",
                  "Huishouden: 2 personen", "Werk: Loondienst, Acme BV", "Bruto maandinkomen"]
        positions = [body.index(label) for label in labels]
        self.assertEqual(positions, sorted(positions))
        self.assertIn("Woning: Teststraat 1, €900", body)
        self.assertTrue(body.rstrip().endswith("Groet, Zoë"))

    def test_unset_values_skipped_and_single_person(self):
        a = replace(APPLICANT_ZOE, date_of_birth=None, household_size=1, employer=None,
                    gross_monthly_income=None)
        body = self.render(applicant=a).get_content()
        self.assertNotIn("Geboortedatum:", body)
        self.assertNotIn("Bruto maandinkomen", body)
        self.assertIn("Huishouden: 1 persoon", body)
        self.assertIn("Werk: Loondienst", body)
        self.assertNotIn("Acme", body)

    def test_placeholders(self):
        p = listing_placeholders(make_listing(raw_features={"street": "Spui", "house_number": "1"}))
        self.assertEqual(p["address"], "Spui 1")
        self.assertEqual(p["price"], "€900")
        self.assertEqual(p["link"], "https://example.com/listing/1")
        self.assertEqual(p["city"], "Delft")
        self.assertEqual(p["title"], "Teststraat 1")
        self.assertEqual(listing_placeholders(make_listing(rent_price=None))["price"], "")

    def test_mask_preview(self):
        masked = mask_preview(self.render().get_content(), APPLICANT_ZOE)
        for secret in ("zoe@example.com", "0612345678", "1995-02-03", "4200"):
            self.assertNotIn(secret, masked)
        self.assertIn("Naam: Zoë Brühl", masked)
        self.assertIn("•••", masked)


class CheckLoginTests(unittest.TestCase):
    def test_success_quits(self):
        with patch("src.apply.sites.email.smtplib.SMTP") as smtp_cls:
            check_smtp_login(ACCOUNT, 5)
        smtp = smtp_cls.return_value
        smtp.starttls.assert_called_once()
        smtp.login.assert_called_once_with("me@gmail.com", "app-password")
        smtp.quit.assert_called_once()

    def test_auth_error_needs_user(self):
        with patch("src.apply.sites.email.smtplib.SMTP") as smtp_cls:
            smtp_cls.return_value.login.side_effect = smtplib.SMTPAuthenticationError(535, b"no")
            with self.assertRaises(NeedsUserError) as cm:
                check_smtp_login(ACCOUNT, 5)
        self.assertEqual(str(cm.exception), "Gmail refused the login. Check the app password with /accounts.")

    def test_connection_error_fails(self):
        with patch("src.apply.sites.email.smtplib.SMTP", side_effect=OSError("secret host")):
            with self.assertRaises(ApplyFailedError) as cm:
                check_smtp_login(ACCOUNT, 5)
        self.assertEqual(str(cm.exception), "Couldn't reach the mail server.")


class EmailApplicationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.store = SQLiteStore(Path(self.tmp.name) / "test.db")
        self.apply = ApplyStore(self.store, SecretBox.from_key(SecretBox.generate_key()))
        self.profile = self.store.create_profile(
            owner_user_id=42, channel_id=100, max_rent_eur=1000, min_size_m2=40,
            preferred_bedrooms=2, allow_close_match=True, municipalities=("delft",),
        )
        self.store.upsert_listing(make_listing())
        self.apply.save_applicant(self.profile.id, APPLICANT_ZOE)
        self.apply.save_account(self.profile.id, ACCOUNT)
        self.app = self.apply.create_application(self.profile.id, "alpha:1", "k", "email", None)[0]

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def run_email_application(self, **settings_overrides):
        settings = make_settings(**settings_overrides)
        service = FakeService(EmailAdapter(settings), options={"to": "info@thres.nl"})
        return run_application(
            self.app.id, store=self.store, apply_store=self.apply, service=service, settings=settings
        )

    def test_registered(self):
        self.assertIs(APPLY_FACTORIES["email"], EmailAdapter)

    def test_send_once_then_timeout_is_unknown(self):
        with patch("src.apply.sites.email.smtplib.SMTP") as smtp_cls:
            smtp = smtp_cls.return_value
            smtp.send_message.side_effect = TimeoutError()
            result = self.run_email_application()
        self.assertEqual(result.state, SUBMISSION_UNKNOWN)
        self.assertEqual(smtp.send_message.call_count, 1)

    def test_refused_recipient_is_not_reported_as_sent(self):
        with patch("src.apply.sites.email.smtplib.SMTP") as smtp_cls:
            smtp = smtp_cls.return_value
            smtp.send_message.return_value = {"info@thres.nl": (553, b"bad")}
            result = self.run_email_application()
        self.assertEqual(result.state, SUBMISSION_UNKNOWN)
        self.assertEqual(smtp.send_message.call_count, 1)
        self.assertNotIn("info@thres.nl", result.detail)

    def test_auth_failure_needs_user_and_nothing_sent(self):
        with patch("src.apply.sites.email.smtplib.SMTP") as smtp_cls:
            smtp_cls.return_value.login.side_effect = smtplib.SMTPAuthenticationError(535, b"no")
            result = self.run_email_application()
        self.assertEqual(result.state, AWAITING_USER)
        smtp_cls.return_value.send_message.assert_not_called()

    def test_connect_failure_fails_before_sending(self):
        with patch("src.apply.sites.email.smtplib.SMTP", side_effect=OSError("boom")):
            result = self.run_email_application()
        self.assertEqual(result.state, FAILED)
        self.assertEqual(result.detail, "Couldn't reach the mail server.")

    def test_success_sends_copy_to_sender(self):
        with patch("src.apply.sites.email.smtplib.SMTP") as smtp_cls:
            result = self.run_email_application()
        self.assertEqual(result.state, SUBMITTED)
        self.assertEqual(result.detail, "Email sent to info@thres.nl")
        smtp = smtp_cls.return_value
        self.assertEqual(smtp.send_message.call_args.kwargs["to_addrs"], ["info@thres.nl", "me@gmail.com"])
        smtp.quit.assert_called_once()
        self.assertEqual(smtp_cls.call_args.args[:2], ("smtp.gmail.com", 587))
        self.assertEqual(smtp_cls.call_args.kwargs["timeout"], 5)

    def test_dry_run_preview_masks_personal_values(self):
        with patch("src.apply.sites.email.smtplib.SMTP") as smtp_cls:
            result = self.run_email_application(apply_dry_run=True)
        smtp_cls.assert_not_called()
        self.assertIn("Naam: Zoë Brühl", result.preview)
        for secret in ("0612345678", "zoe@example.com", "1995-02-03", "4200"):
            self.assertNotIn(secret, result.preview)


if __name__ == "__main__":
    unittest.main()
