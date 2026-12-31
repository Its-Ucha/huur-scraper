from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from src.apply.base import ApplyFailedError, NeedsUserError
from src.apply.crypto import SecretBox
from src.apply.models import GMAIL_HOST, GMAIL_PORT, SMTP_SITE, Applicant, SiteAccount
from src.apply.sites.email import EmailAdapter
from src.bot.account_views import AccountsPanel, SmtpModal, accounts_panel_message
from src.bot.applicant_views import (
    ApplicantPanel,
    ConfirmDeleteApplicantView,
    MotivationModal,
    PersonalModal,
    SituationModal,
    applicant_panel_message,
)
from src.storage.apply_store import ApplyStore
from src.storage.sqlite_store import SQLiteStore
from tests.helpers import make_settings
from tests.test_profile_views import fake_interaction

PASSWORD = "abcdefghijklmnop"


def smtp_interaction():
    interaction = fake_interaction()
    interaction.followup = SimpleNamespace(send=AsyncMock())
    interaction.edit_original_response = AsyncMock()
    return interaction


def set_value(item, value: str) -> None:
    item._value = value


def deferring_interaction(on_defer=None):
    """An interaction whose defer records `on_defer()` at the moment it is awaited."""
    interaction = smtp_interaction()
    seen: list = []

    async def defer(*args, **kwargs):
        seen.append(on_defer() if on_defer else True)

    interaction.response.defer = AsyncMock(side_effect=defer)
    interaction.seen_at_defer = seen
    return interaction


class ApplicantViewTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.store = SQLiteStore(Path(self.tmp.name) / "test.db")
        self.apply_store = ApplyStore(self.store, SecretBox.from_key(SecretBox.generate_key()))
        self.bot = MagicMock()
        self.bot.store = self.store
        self.bot.apply_store = self.apply_store
        self.bot.settings = make_settings()
        self.bot.apply_service.configured_sources.return_value = ["mail_source"]
        self.bot.apply_service.adapter_class.return_value = EmailAdapter
        self.profile = self.store.create_profile(
            owner_user_id=42, channel_id=100, max_rent_eur=1000, min_size_m2=40,
            preferred_bedrooms=2, allow_close_match=True, municipalities=("delft",),
        )

    async def asyncTearDown(self) -> None:
        self.tmp.cleanup()

    def linked(self) -> set[str]:
        return self.apply_store.account_sites(self.profile.id)

    def embed_text(self, message: dict) -> str:
        embed = message["embed"]
        return "\n".join(f"{f.name} {f.value}" for f in embed.fields) + (embed.description or "")

    async def test_personal_modal_saves_and_masks(self) -> None:
        modal = PersonalModal(self.bot, self.profile, None)
        set_value(modal.full_name, "Jan Jansen")
        set_value(modal.email, "jan@example.nl")
        set_value(modal.phone, "0612345678")
        set_value(modal.date_of_birth, "03-02-1995")
        set_value(modal.current_city, "")
        interaction = deferring_interaction(lambda: self.apply_store.get_applicant(self.profile.id))
        await modal.on_submit(interaction)
        # Deferred before anything was written, then the panel was edited.
        self.assertEqual(interaction.seen_at_defer, [None])
        saved = self.apply_store.get_applicant(self.profile.id)
        self.assertEqual(saved.full_name, "Jan Jansen")
        self.assertEqual(saved.date_of_birth, "1995-02-03")
        self.assertIsNone(saved.current_city)
        interaction.response.edit_message.assert_not_called()
        self.assertEqual(interaction.edit_original_response.call_args.kwargs["content"], "Saved.")
        shown = self.embed_text(interaction.edit_original_response.call_args.kwargs)
        self.assertIn("J•••", shown)
        self.assertNotIn("Jan Jansen", shown)

    async def test_invalid_input_saves_nothing(self) -> None:
        modal = PersonalModal(self.bot, self.profile, None)
        set_value(modal.full_name, "Jan")
        set_value(modal.email, "not-an-email")
        interaction = fake_interaction()
        await modal.on_submit(interaction)
        self.assertIsNone(self.apply_store.get_applicant(self.profile.id))
        self.assertTrue(interaction.response.send_message.call_args.kwargs["ephemeral"])

    async def test_situation_save_keeps_personal_fields(self) -> None:
        self.apply_store.save_applicant(self.profile.id, Applicant(full_name="Jan"))
        current = self.apply_store.get_applicant(self.profile.id)
        modal = SituationModal(self.bot, self.profile, current)
        set_value(modal.household_size, "2")
        set_value(modal.employment_type, "Employed")
        set_value(modal.employer, "")
        set_value(modal.gross_monthly_income, "€ 4.200")
        await modal.on_submit(smtp_interaction())
        saved = self.apply_store.get_applicant(self.profile.id)
        self.assertEqual((saved.full_name, saved.household_size, saved.gross_monthly_income), ("Jan", 2, 4200))

    async def test_motivation_modal_saves_and_hides_content(self) -> None:
        modal = MotivationModal(self.bot, self.profile, None)
        set_value(modal.motivation, "I love {address}")
        set_value(modal.signature, "Jan")
        interaction = smtp_interaction()
        await modal.on_submit(interaction)
        saved = self.apply_store.get_applicant(self.profile.id)
        self.assertEqual(saved.motivation, "I love {address}")
        self.assertNotIn("I love", self.embed_text(interaction.edit_original_response.call_args.kwargs))

    async def test_ready_to_apply_lists_sources(self) -> None:
        full = Applicant(full_name="Jan", email="a@b.nl", phone="06", motivation="hi")
        self.assertIn("none yet", self.embed_text(applicant_panel_message(self.bot, self.profile, full, self.linked())))
        self.apply_store.save_account(
            self.profile.id, SiteAccount(SMTP_SITE, "a@gmail.com", PASSWORD, GMAIL_HOST, GMAIL_PORT)
        )
        self.assertIn("mail_source", self.embed_text(applicant_panel_message(self.bot, self.profile, full, self.linked())))
        self.assertIn(
            "none yet", self.embed_text(applicant_panel_message(self.bot, self.profile, Applicant(), self.linked()))
        )

    async def test_panel_buttons(self) -> None:
        panel = ApplicantPanel(self.bot, self.profile)
        self.assertEqual(
            [c.label for c in panel.children],
            ["Personal", "Situation", "Motivation", "Delete my applicant data"],
        )

    async def test_delete_removes_applicant_and_accounts(self) -> None:
        self.apply_store.save_applicant(self.profile.id, Applicant(full_name="Jan"))
        self.apply_store.save_account(
            self.profile.id, SiteAccount(SMTP_SITE, "a@gmail.com", PASSWORD, GMAIL_HOST, GMAIL_PORT)
        )
        view = ConfirmDeleteApplicantView(self.bot, self.profile)
        interaction = deferring_interaction(lambda: self.apply_store.get_applicant(self.profile.id))
        await view.confirm.callback(interaction)
        self.assertEqual(interaction.seen_at_defer[0].full_name, "Jan")
        self.assertIsNone(self.apply_store.get_applicant(self.profile.id))
        self.assertEqual(self.apply_store.account_sites(self.profile.id), set())
        interaction.response.edit_message.assert_not_called()
        self.assertEqual(
            interaction.edit_original_response.call_args.kwargs["content"], "Applicant data deleted."
        )

    async def test_smtp_modal_saves_after_successful_login(self) -> None:
        modal = SmtpModal(self.bot, self.profile)
        set_value(modal.address, " me@gmail.com ")
        set_value(modal.password, "abcd efgh ijkl mnop")
        interaction = smtp_interaction()
        with patch("src.bot.account_views.check_smtp_login") as check:
            await modal.on_submit(interaction)
        check.assert_called_once()
        account = self.apply_store.get_account(self.profile.id, SMTP_SITE)
        self.assertEqual(
            (account.username, account.password, account.host, account.port),
            ("me@gmail.com", PASSWORD, GMAIL_HOST, GMAIL_PORT),
        )
        self.assertEqual(interaction.edit_original_response.call_args.kwargs["content"], "Email linked.")

    async def test_smtp_modal_saves_only_after_successful_login(self) -> None:
        for error in (NeedsUserError("Gmail refused the login."), ApplyFailedError("Could not connect.")):
            modal = SmtpModal(self.bot, self.profile)
            set_value(modal.address, "me@gmail.com")
            set_value(modal.password, PASSWORD)
            interaction = smtp_interaction()
            with patch("src.bot.account_views.check_smtp_login", side_effect=error):
                await modal.on_submit(interaction)
            self.assertIsNone(self.apply_store.get_account(self.profile.id, SMTP_SITE))
            sent = interaction.followup.send.call_args
            self.assertEqual(sent.args[0], str(error))
            self.assertNotIn(PASSWORD, str(sent))

    async def test_smtp_modal_rejects_bad_password_length(self) -> None:
        modal = SmtpModal(self.bot, self.profile)
        set_value(modal.address, "me@gmail.com")
        set_value(modal.password, "short")
        interaction = fake_interaction()
        with patch("src.bot.account_views.check_smtp_login") as check:
            await modal.on_submit(interaction)
        check.assert_not_called()
        self.assertIsNone(self.apply_store.get_account(self.profile.id, SMTP_SITE))

    async def test_accounts_panel_and_remove(self) -> None:
        self.assertIn("not linked", self.embed_text(accounts_panel_message(self.bot, self.profile, self.linked())))
        self.apply_store.save_account(
            self.profile.id, SiteAccount(SMTP_SITE, "a@gmail.com", PASSWORD, GMAIL_HOST, GMAIL_PORT)
        )
        message = accounts_panel_message(self.bot, self.profile, self.linked())
        self.assertNotIn("not linked", self.embed_text(message))
        self.assertNotIn("a@gmail.com", self.embed_text(message))
        interaction = deferring_interaction(lambda: self.apply_store.account_sites(self.profile.id))
        await AccountsPanel(self.bot, self.profile).remove_email.callback(interaction)
        self.assertEqual(interaction.seen_at_defer, [{SMTP_SITE}])
        self.assertEqual(self.apply_store.account_sites(self.profile.id), set())
        self.assertEqual(interaction.edit_original_response.call_args.kwargs["content"], "Email removed.")

    async def test_accounts_panel_lists_portal_sites(self) -> None:
        portal = type("Portal", (), {"account_site": "portal_x", "required_fields": frozenset()})
        self.bot.apply_service.adapter_class.return_value = portal
        self.assertIn("portal_x", self.embed_text(accounts_panel_message(self.bot, self.profile, self.linked())))


if __name__ == "__main__":
    unittest.main()
