"""Apply button handling and the messages posted when an application finishes."""

from __future__ import annotations

import asyncio
import datetime as dt
import logging

import discord

from src.apply.models import (
    Applicant,
    AWAITING_USER,
    CANCELLED,
    FAILED,
    QUEUED,
    SUBMISSION_UNKNOWN,
    SUBMITTED,
    ApplyResult,
)
from src.bot.apply_embeds import STATE_LABELS, build_apply_result_message
from src.bot.checks import owns_alert_channel
from src.bot.listing_actions import build_listing_view, pin_for_mark
from src.filtering.rules import evaluate_listing
from src.models.mark import APPLIED, ListingMark
from src.notify.discord_notifier import build_listing_embed
from src.storage.apply_store import InvalidTransitionError

logger = logging.getLogger(__name__)

NOT_OWNER = "These buttons only work for the owner of this channel."
APPLIED_NOTE = "Applied by bot"
BUTTON_STYLES = {
    "retry": ("Retry", discord.ButtonStyle.primary),
    "sent": ("It was sent", discord.ButtonStyle.success),
    "notsent": ("It wasn't, retry", discord.ButtonStyle.secondary),
    "dismiss": ("Dismiss", discord.ButtonStyle.secondary),
}


class ApplicationButton(
    discord.ui.DynamicItem[discord.ui.Button],
    template=r"ap:(?P<action>retry|sent|notsent|dismiss):(?P<id>\d+)",
):
    def __init__(self, action: str, application_id: int) -> None:
        label, style = BUTTON_STYLES[action]
        super().__init__(
            discord.ui.Button(label=label, style=style, custom_id=f"ap:{action}:{application_id}")
        )
        self.action = action
        self.application_id = application_id

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match):
        return cls(match["action"], int(match["id"]))

    async def callback(self, interaction: discord.Interaction) -> None:
        await handle_application_button(interaction.client, interaction, self.action, self.application_id)


async def handle_apply(bot, interaction: discord.Interaction, listing_ref: str) -> None:
    await interaction.response.defer(ephemeral=True, thinking=True)

    async def reply(text: str) -> None:
        await interaction.followup.send(text, ephemeral=True)

    store = bot.store
    apply_store = bot.apply_store
    profile = await asyncio.to_thread(store.get_profile, interaction.user.id)
    if not owns_alert_channel(profile, interaction.channel_id):
        await reply(NOT_OWNER)
        return
    source = listing_ref.split(":", 1)[0]
    if not bot.apply_service.available(source, interaction.user.id):
        await reply("Applying isn't available for this site right now.")
        return
    listing = await asyncio.to_thread(store.get_latest_listing, listing_ref)
    if listing is None:
        await reply("This listing is no longer stored.")
        return

    adapter_cls = bot.apply_service.adapter_class(source)
    applicant = await asyncio.to_thread(apply_store.get_applicant, profile.id)
    sites = await asyncio.to_thread(apply_store.account_sites, profile.id)
    required = adapter_cls.required_fields
    missing_fields = (applicant or Applicant()).missing(required)
    parts = []
    if missing_fields:
        parts.append(f"fill in {', '.join(missing_fields)} with /applicant")
    if adapter_cls.account_site is not None and adapter_cls.account_site not in sites:
        parts.append(f"link your {adapter_cls.account_site} account with /accounts")
    if parts:
        await reply("Set up first: " + "; ".join(parts))
        return

    application, created = await asyncio.to_thread(
        apply_store.create_application,
        profile.id, listing_ref, listing.dedupe_key(), adapter_cls.name, interaction.message.id,
    )
    if not created:
        label = STATE_LABELS.get(application.state, application.state).lower()
        await reply(f"Already {label} for this listing.")
        return
    bot.apply_worker.enqueue(application.id)
    await reply("Applying… I'll post the result under the alert.")


async def _fetch_alert(channel, alert_message_id: int | None):
    if alert_message_id is None:
        return None
    try:
        return await channel.fetch_message(alert_message_id)
    except (discord.NotFound, discord.HTTPException):
        return None


async def _mark_applied(bot, profile, listing_ref: str, alert) -> None:
    """Store the applied mark, restyle the alert and pin it. `alert` may be None."""
    marked_at = dt.datetime.now(tz=dt.timezone.utc).isoformat()
    await asyncio.to_thread(bot.store.set_mark, profile.id, listing_ref, APPLIED, marked_at)
    if alert is None:
        return
    listing = await asyncio.to_thread(bot.store.get_latest_listing, listing_ref)
    if listing is None:
        return
    mark = ListingMark(APPLIED, marked_at)
    embed = build_listing_embed(
        listing, evaluate_listing(listing, profile), mark, applied_note=APPLIED_NOTE
    )
    try:
        await alert.edit(embed=embed, view=build_listing_view(listing, mark))
    except discord.HTTPException as error:
        logger.warning("Restyling alert message=%s failed: %s", alert.id, error)
    if await pin_for_mark(alert, mark) is not None:
        logger.warning("Could not pin applied alert message=%s", alert.id)


async def post_apply_result(bot, application_id: int, result: ApplyResult) -> None:
    apply_store = bot.apply_store
    application = await asyncio.to_thread(apply_store.get_application, application_id)
    if application is None:
        logger.warning("Apply result for unknown application_id=%s", application_id)
        return
    profile = await asyncio.to_thread(bot.store.get_profile_by_id, application.profile_id)
    channel = await bot.resolve_channel(profile.channel_id) if profile is not None else None
    source = application.listing_ref.split(":", 1)[0]
    alert = None
    if channel is None:
        # Only the reply, restyle and pin need the channel; the mark and ops pings still go out.
        logger.warning("No channel for apply result application_id=%s", application_id)
    else:
        listing = await asyncio.to_thread(bot.store.get_latest_listing, application.listing_ref)
        title = listing.title if listing is not None and listing.title else application.listing_ref
        message = build_apply_result_message(application, result, title)
        kwargs = {"embed": message["embed"]}
        if message["view"] is not None:
            kwargs["view"] = message["view"]

        alert = await _fetch_alert(channel, application.alert_message_id)
        try:
            if alert is not None:
                await alert.reply(**kwargs)
            else:
                await channel.send(**kwargs)
        except discord.HTTPException as error:
            logger.warning("Posting apply result application_id=%s failed: %s", application_id, error)

    if result.state == SUBMITTED and profile is not None:
        await _mark_applied(bot, profile, application.listing_ref, alert)
    if result.auto_disabled:
        await asyncio.to_thread(
            bot.notifier.notify_ops,
            f"[APPLY_DISABLED] {source} after 3 failures; /apply-adapters to re-enable",
        )
    if result.state == FAILED:
        await asyncio.to_thread(
            bot.notifier.notify_ops, f"[APPLY_FAILED] {source} application={application_id}: {result.detail}"
        )


async def handle_application_button(bot, interaction: discord.Interaction, action: str, application_id: int) -> None:
    await interaction.response.defer()
    apply_store = bot.apply_store
    if apply_store is None:
        await interaction.followup.send("Applying is switched off.", ephemeral=True)
        return
    profile = await asyncio.to_thread(bot.store.get_profile, interaction.user.id)
    application = await asyncio.to_thread(apply_store.get_application, application_id)
    if application is None:
        await interaction.followup.send("This application is no longer stored.", ephemeral=True)
        return
    if profile is None or application.profile_id != profile.id:
        await interaction.followup.send(NOT_OWNER, ephemeral=True)
        return

    to_state = {"retry": QUEUED, "notsent": QUEUED, "sent": SUBMITTED, "dismiss": CANCELLED}[action]
    allowed_from = {
        "retry": (FAILED, AWAITING_USER),
        "notsent": (SUBMISSION_UNKNOWN,),
        "sent": (SUBMISSION_UNKNOWN,),
        "dismiss": (FAILED, AWAITING_USER),
    }[action]
    if action in ("retry", "notsent"):
        source = application.listing_ref.split(":", 1)[0]
        if not bot.apply_service.available(source, interaction.user.id):
            await interaction.followup.send("Applying isn't available for this site right now.", ephemeral=True)
            return
    try:
        if application.state not in allowed_from:
            raise InvalidTransitionError(f"{application.state} -> {to_state} via {action}")
        await asyncio.to_thread(apply_store.transition, application_id, to_state, "", f"button:{action}")
    except InvalidTransitionError:
        await interaction.followup.send("This application has already moved on.", ephemeral=True)
        return

    if to_state == QUEUED:
        bot.apply_worker.enqueue(application_id)
    elif to_state == SUBMITTED:
        channel = await bot.resolve_channel(profile.channel_id)
        alert = await _fetch_alert(channel, application.alert_message_id) if channel is not None else None
        await _mark_applied(bot, profile, application.listing_ref, alert)
    await interaction.edit_original_response(view=None)
