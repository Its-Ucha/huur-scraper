from __future__ import annotations

import asyncio
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import discord

from src.apply.base import AdapterOutcome, ApplyAdapter
from src.apply.config import ApplyConfig
from src.apply.crypto import SecretBox
from src.apply.models import (
    AWAITING_USER,
    CANCELLED,
    FAILED,
    QUEUED,
    SUBMISSION_UNKNOWN,
    SUBMITTED,
    Applicant,
    ApplyResult,
    SiteAccount,
)
from src.apply.service import ApplyService
from src.bot.apply_actions import (
    ApplicationButton,
    handle_apply,
    handle_application_button,
    post_apply_result,
)
from src.bot.apply_embeds import build_applications_embed, build_apply_result_message
from src.models.mark import APPLIED
from src.storage.apply_store import ApplyStore
from src.storage.sqlite_store import SQLiteStore
from tests.helpers import make_listing, make_settings

SOURCE = "alpha"


class SmtpAdapter(ApplyAdapter):
    name = "smtp-test"
    account_site = "smtp"
    required_fields = frozenset({"full_name", "email"})

    def apply(self, ctx):
        return AdapterOutcome("ok")


class FakeWorker:
    def __init__(self) -> None:
        self.enqueued: list[int] = []

    def enqueue(self, application_id: int) -> None:
        self.enqueued.append(application_id)


class ApplyActionsBase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.store = SQLiteStore(Path(self.tmp.name) / "test.db")
        self.apply_store = ApplyStore(self.store, SecretBox.from_key(SecretBox.generate_key()))
        self.profile = self.store.create_profile(
            owner_user_id=42,
            channel_id=100,
            max_rent_eur=1000,
            min_size_m2=40,
            preferred_bedrooms=2,
            allow_close_match=True,
            municipalities=("delft",),
        )
        self.store.upsert_listing(make_listing())
        self.worker = FakeWorker()
        self.alert = SimpleNamespace(
            id=555, pinned=False, pin=AsyncMock(), unpin=AsyncMock(), edit=AsyncMock(), reply=AsyncMock()
        )
        self.channel = SimpleNamespace(
            fetch_message=AsyncMock(return_value=self.alert), send=AsyncMock()
        )
        self.bot = SimpleNamespace(
            store=self.store,
            apply_store=self.apply_store,
            apply_worker=self.worker,
            apply_service=self.service(),
            notifier=MagicMock(),
            resolve_channel=AsyncMock(return_value=self.channel),
        )

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def service(self, users=(42,)) -> ApplyService:
        settings = make_settings(apply_enabled=True, apply_user_ids=list(users))
        configs = {SOURCE: ApplyConfig(SOURCE, "smtp-test", True, {})}
        return ApplyService(
            settings, self.store, configs, {"smtp-test": SmtpAdapter}, SecretBox.from_key(SecretBox.generate_key())
        )

    def ready_user(self) -> None:
        self.apply_store.save_applicant(self.profile.id, Applicant(full_name="A B", email="a@b.nl"))
        self.apply_store.save_account(self.profile.id, SiteAccount("smtp", "u", "p"))

    def interaction(self, user_id=42, channel_id=100):
        return SimpleNamespace(
            user=SimpleNamespace(id=user_id),
            channel_id=channel_id,
            message=SimpleNamespace(id=555),
            response=SimpleNamespace(defer=AsyncMock()),
            followup=SimpleNamespace(send=AsyncMock()),
            edit_original_response=AsyncMock(),
        )

    def tap(self, ref: str, user_id=42, channel_id=100):
        self.last = self.interaction(user_id, channel_id)
        asyncio.run(handle_apply(self.bot, self.last, ref))
        return self.last

    def last_ephemeral(self) -> str:
        call = self.last.followup.send.call_args
        self.assertTrue(call.kwargs["ephemeral"])
        return call.args[0]

    def assert_ephemeral(self, text: str) -> None:
        self.assertEqual(self.last_ephemeral(), text)

    def make_app(self, state=QUEUED):
        listing = make_listing()
        app, _ = self.apply_store.create_application(
            self.profile.id, "alpha:1", listing.dedupe_key(), "smtp-test", 555
        )
        if state == FAILED:
            app = self.apply_store.transition(app.id, FAILED, "boom")
        elif state == AWAITING_USER:
            app = self.apply_store.transition(app.id, AWAITING_USER, "log in")
        elif state == SUBMISSION_UNKNOWN:
            self.apply_store.transition(app.id, "submitting")
            app = self.apply_store.transition(app.id, SUBMISSION_UNKNOWN, "?")
        return app


class HandleApplyTests(ApplyActionsBase):
    def test_tap_refused_when_owner_no_longer_allowed(self) -> None:
        self.bot.apply_service = self.service(users=[])
        self.ready_user()
        self.tap("alpha:1")
        self.assert_ephemeral("Applying isn't available for this site right now.")
        self.assertEqual(self.worker.enqueued, [])

    def test_tap_refused_when_source_auto_disabled(self) -> None:
        self.ready_user()
        for _ in range(3):
            self.bot.apply_service.record_outcome(SOURCE, FAILED)
        self.tap("alpha:1")
        self.assert_ephemeral("Applying isn't available for this site right now.")
        self.assertEqual(self.worker.enqueued, [])

    def test_tap_by_other_user_is_refused(self) -> None:
        self.tap("alpha:1", user_id=99)
        self.assert_ephemeral("These buttons only work for the owner of this channel.")
        self.assertEqual(self.worker.enqueued, [])

    def test_tap_on_unknown_listing(self) -> None:
        self.tap("alpha:gone")
        self.assert_ephemeral("This listing is no longer stored.")

    def test_tap_missing_setup_lists_what_to_do(self) -> None:
        self.tap("alpha:1")
        text = self.last_ephemeral()
        self.assertTrue(text.startswith("Set up first: "))
        self.assertIn("/applicant", text)
        self.assertIn("/accounts", text)
        self.assertIn("full_name, email", text)
        self.assertEqual(self.worker.enqueued, [])

    def test_tap_missing_only_account(self) -> None:
        self.apply_store.save_applicant(self.profile.id, Applicant(full_name="A B", email="a@b.nl"))
        self.tap("alpha:1")
        text = self.last_ephemeral()
        self.assertNotIn("/applicant", text)
        self.assertIn("/accounts", text)

    def test_tap_queues_and_replies(self) -> None:
        self.ready_user()
        interaction = self.tap("alpha:1")
        self.assertEqual(len(self.worker.enqueued), 1)
        self.assertEqual(self.last_ephemeral(), "Applying… I'll post the result under the alert.")
        interaction.response.defer.assert_awaited_once_with(ephemeral=True, thinking=True)
        app = self.apply_store.get_application(self.worker.enqueued[0])
        self.assertEqual((app.state, app.alert_message_id, app.adapter), (QUEUED, 555, "smtp-test"))

    def test_double_tap_queues_once(self) -> None:
        self.ready_user()
        self.tap("alpha:1")
        self.tap("alpha:1")
        self.assertEqual(len(self.worker.enqueued), 1)
        self.assertIn("Already", self.last_ephemeral())


class PostResultTests(ApplyActionsBase):
    def test_submitted_result_marks_restyles_and_pins_alert(self) -> None:
        app = self.make_app()
        result = ApplyResult(SUBMITTED, "sent")
        asyncio.run(post_apply_result(self.bot, app.id, result))
        self.assertEqual(self.store.get_marks(self.profile.id)["alpha:1"].state, APPLIED)
        self.alert.reply.assert_awaited_once()
        self.assertTrue(self.alert.edit.call_args.kwargs["embed"].footer.text.endswith("· Applied by bot"))
        self.alert.pin.assert_awaited_once()
        self.bot.notifier.notify_ops.assert_not_called()

    def test_falls_back_to_channel_when_alert_is_gone(self) -> None:
        app = self.make_app()
        response = SimpleNamespace(status=404, reason="Not Found")
        self.channel.fetch_message.side_effect = discord.NotFound(response, "gone")
        asyncio.run(post_apply_result(self.bot, app.id, ApplyResult(SUBMITTED, "sent")))
        self.channel.send.assert_awaited_once()
        self.alert.edit.assert_not_called()
        self.alert.pin.assert_not_called()
        self.assertEqual(self.store.get_marks(self.profile.id)["alpha:1"].state, APPLIED)

    def test_pin_failure_is_logged_not_raised(self) -> None:
        app = self.make_app()
        self.alert.pin.side_effect = discord.HTTPException(
            SimpleNamespace(status=400, reason="Bad Request"), "Max pins"
        )
        with self.assertLogs("src.bot.listing_actions", level="WARNING"):
            asyncio.run(post_apply_result(self.bot, app.id, ApplyResult(SUBMITTED, "sent")))

    def test_missing_channel_still_marks_applied(self) -> None:
        app = self.make_app()
        self.bot.resolve_channel = AsyncMock(return_value=None)
        with self.assertLogs("src.bot.apply_actions", level="WARNING"):
            asyncio.run(post_apply_result(self.bot, app.id, ApplyResult(SUBMITTED, "sent")))
        self.assertEqual(self.store.get_marks(self.profile.id)["alpha:1"].state, APPLIED)
        self.alert.reply.assert_not_called()
        self.alert.edit.assert_not_called()
        self.alert.pin.assert_not_called()

    def test_missing_channel_still_pings_ops(self) -> None:
        app = self.make_app()
        self.bot.resolve_channel = AsyncMock(return_value=None)
        with self.assertLogs("src.bot.apply_actions", level="WARNING"):
            asyncio.run(post_apply_result(self.bot, app.id, ApplyResult(FAILED, "x", auto_disabled=True)))
        texts = [c.args[0] for c in self.bot.notifier.notify_ops.call_args_list]
        self.assertEqual(texts, [
            "[APPLY_DISABLED] alpha after 3 failures; /apply-adapters to re-enable",
            f"[APPLY_FAILED] alpha application={app.id}: x",
        ])
        self.assertEqual(self.store.get_marks(self.profile.id), {})

    def test_failed_result_posts_ops_without_personal_data(self) -> None:
        app = self.make_app()
        asyncio.run(post_apply_result(self.bot, app.id, ApplyResult(FAILED, "The form changed.")))
        self.bot.notifier.notify_ops.assert_called_once_with(
            f"[APPLY_FAILED] alpha application={app.id}: The form changed."
        )
        self.assertEqual(self.store.get_marks(self.profile.id), {})

    def test_auto_disabled_posts_ops(self) -> None:
        app = self.make_app()
        asyncio.run(post_apply_result(self.bot, app.id, ApplyResult(FAILED, "x", auto_disabled=True)))
        texts = [c.args[0] for c in self.bot.notifier.notify_ops.call_args_list]
        self.assertIn("[APPLY_DISABLED] alpha after 3 failures; /apply-adapters to re-enable", texts)


class ResultMessageTests(ApplyActionsBase):
    def ids(self, state, preview=None):
        app = self.make_app()
        message = build_apply_result_message(
            app, ApplyResult(state, "x", preview=preview), "T"
        )
        return app, message

    def test_unknown_result_offers_sent_and_retry(self) -> None:
        app, msg = self.ids(SUBMISSION_UNKNOWN)
        self.assertEqual(
            [c.custom_id for c in msg["view"].children], [f"ap:sent:{app.id}", f"ap:notsent:{app.id}"]
        )
        self.assertEqual([c.item.label for c in msg["view"].children], ["It was sent", "It wasn't, retry"])

    def test_failed_offers_retry_and_dismiss(self) -> None:
        app = self.make_app(FAILED)
        msg = build_apply_result_message(app, ApplyResult(FAILED, "x"), "T")
        self.assertEqual(
            [c.custom_id for c in msg["view"].children], [f"ap:retry:{app.id}", f"ap:dismiss:{app.id}"]
        )

    def test_awaiting_offers_retry_and_dismiss(self) -> None:
        app = self.make_app(AWAITING_USER)
        msg = build_apply_result_message(app, ApplyResult(AWAITING_USER, "x"), "T")
        self.assertEqual(
            [c.custom_id for c in msg["view"].children], [f"ap:retry:{app.id}", f"ap:dismiss:{app.id}"]
        )

    def test_submitted_has_no_buttons(self) -> None:
        _, msg = self.ids(SUBMITTED)
        self.assertIsNone(msg["view"])

    def test_cancelled_shows_truncated_preview(self) -> None:
        _, msg = self.ids(CANCELLED, preview="p" * 2000)
        self.assertIsNone(msg["view"])
        description = msg["embed"].description
        self.assertIn("```", description)
        self.assertLessEqual(description.count("p"), 1000)

    def test_applications_embed_lists_rows(self) -> None:
        app = self.make_app(FAILED)
        embed = build_applications_embed([(app, "Teststraat 1")])
        self.assertIn("Teststraat 1", embed.description)
        self.assertIn("Failed", embed.description)


class ApplicationButtonTests(ApplyActionsBase):
    def press(self, app, action, user_id=42):
        interaction = self.interaction(user_id)
        asyncio.run(handle_application_button(self.bot, interaction, action, app.id))
        return interaction

    def test_template_matches(self) -> None:
        pattern = ApplicationButton.__discord_ui_compiled_template__
        for action in ("retry", "sent", "notsent", "dismiss"):
            self.assertEqual(pattern.fullmatch(f"ap:{action}:12")["id"], "12")
        self.assertIsNone(pattern.fullmatch("ap:other:12"))

    def test_retry_requeues_and_removes_buttons(self) -> None:
        app = self.make_app(FAILED)
        interaction = self.press(app, "retry")
        self.assertEqual(self.worker.enqueued, [app.id])
        self.assertEqual(self.apply_store.get_application(app.id).state, QUEUED)
        self.assertIsNone(interaction.edit_original_response.call_args.kwargs["view"])

    def test_retry_refused_when_owner_no_longer_allowed(self) -> None:
        for state, action in ((FAILED, "retry"), (SUBMISSION_UNKNOWN, "notsent")):
            with self.subTest(action=action):
                self.setUp()
                app = self.make_app(state)
                self.bot.apply_service = self.service(users=[])
                interaction = self.press(app, action)
                self.assertEqual(
                    interaction.followup.send.call_args.args[0],
                    "Applying isn't available for this site right now.",
                )
                self.assertEqual(self.apply_store.get_application(app.id).state, state)
                self.assertEqual(self.worker.enqueued, [])

    def test_notsent_requeues(self) -> None:
        app = self.make_app(SUBMISSION_UNKNOWN)
        self.press(app, "notsent")
        self.assertEqual(self.worker.enqueued, [app.id])

    def test_dismiss_cancels(self) -> None:
        app = self.make_app(FAILED)
        self.press(app, "dismiss")
        self.assertEqual(self.apply_store.get_application(app.id).state, CANCELLED)
        self.assertEqual(self.worker.enqueued, [])

    def test_dismiss_on_unclear_send_is_refused(self) -> None:
        app = self.make_app(SUBMISSION_UNKNOWN)
        interaction = self.press(app, "dismiss")
        self.assertEqual(interaction.followup.send.call_args.args[0], "This application has already moved on.")
        self.assertEqual(self.apply_store.get_application(app.id).state, SUBMISSION_UNKNOWN)
        self.assertEqual(self.worker.enqueued, [])
        interaction.edit_original_response.assert_not_called()

    def test_sent_submits_marks_and_pins(self) -> None:
        app = self.make_app(SUBMISSION_UNKNOWN)
        self.press(app, "sent")
        self.assertEqual(self.apply_store.get_application(app.id).state, SUBMITTED)
        self.assertEqual(self.store.get_marks(self.profile.id)["alpha:1"].state, APPLIED)
        self.alert.pin.assert_awaited_once()
        self.assertTrue(self.alert.edit.call_args.kwargs["embed"].footer.text.endswith("· Applied by bot"))

    def test_stale_press_says_moved_on(self) -> None:
        app = self.make_app(FAILED)
        self.apply_store.transition(app.id, CANCELLED)
        interaction = self.press(app, "sent")
        self.assertEqual(interaction.followup.send.call_args.args[0], "This application has already moved on.")
        self.assertEqual(self.worker.enqueued, [])

    def test_other_user_is_refused(self) -> None:
        app = self.make_app(FAILED)
        interaction = self.press(app, "retry", user_id=99)
        self.assertEqual(
            interaction.followup.send.call_args.args[0],
            "These buttons only work for the owner of this channel.",
        )
        self.assertEqual(self.apply_store.get_application(app.id).state, FAILED)

    def test_unknown_application(self) -> None:
        interaction = self.interaction()
        asyncio.run(handle_application_button(self.bot, interaction, "retry", 999))
        self.assertEqual(interaction.followup.send.call_args.args[0], "This application is no longer stored.")

    def test_button_with_applying_off_does_not_touch_the_store(self) -> None:
        self.bot.apply_store = None
        interaction = self.interaction()
        asyncio.run(handle_application_button(self.bot, interaction, "dismiss", 1))
        self.assertEqual(
            interaction.followup.send.call_args.args[0], "Applying is switched off."
        )


if __name__ == "__main__":
    unittest.main()
