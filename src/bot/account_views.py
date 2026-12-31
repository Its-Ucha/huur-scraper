from __future__ import annotations

import asyncio
import logging

import discord

from src.apply.base import ApplyFailedError, NeedsUserError
from src.apply.models import GMAIL_HOST, GMAIL_PORT, SMTP_SITE, SiteAccount
from src.apply.sites.email import check_smtp_login
from src.bot.apply_checks import normalize_app_password, validate_email
from src.bot.profile_views import GONE_TEXT, OwnerView, VIEW_TIMEOUT_SECONDS

logger = logging.getLogger(__name__)


def portal_sites(bot) -> list[str]:
    sites = []
    for source in bot.apply_service.configured_sources():
        site = bot.apply_service.adapter_class(source).account_site
        if site and site != SMTP_SITE and site not in sites:
            sites.append(site)
    return sites


def accounts_panel_message(bot, profile, linked: set[str]) -> dict:
    """`linked` is the profile's account sites, fetched by the async caller (no DB access here)."""

    def line(label: str, site: str) -> str:
        return f"**{label}:** {'linked' if site in linked else 'not linked'}"

    lines = [line("Email (Gmail)", SMTP_SITE)] + [line(site, site) for site in portal_sites(bot)]
    embed = discord.Embed(
        title="Your linked accounts", description="\n".join(lines), colour=discord.Colour.blurple()
    )
    return {"embed": embed, "view": AccountsPanel(bot, profile)}


class AccountsPanel(OwnerView):
    def __init__(self, bot, profile) -> None:
        super().__init__(bot, profile.owner_user_id)
        self.profile = profile

    @discord.ui.button(label="Link email", style=discord.ButtonStyle.primary)
    async def link_email(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        profile = self.current_profile()
        if profile is None:
            await interaction.response.edit_message(content=GONE_TEXT, embed=None, view=None)
            return
        await interaction.response.send_modal(SmtpModal(self.bot, profile))

    @discord.ui.button(label="Remove email", style=discord.ButtonStyle.danger)
    async def remove_email(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        profile = self.current_profile()
        if profile is None:
            await interaction.response.edit_message(content=GONE_TEXT, embed=None, view=None)
            return
        await interaction.response.defer()
        await asyncio.to_thread(self.bot.apply_store.delete_account, profile.id, SMTP_SITE)
        linked = await asyncio.to_thread(self.bot.apply_store.account_sites, profile.id)
        await interaction.edit_original_response(
            content="Email removed.", **accounts_panel_message(self.bot, profile, linked)
        )


class SmtpModal(discord.ui.Modal, title="Link your Gmail"):
    def __init__(self, bot, profile) -> None:
        super().__init__(timeout=VIEW_TIMEOUT_SECONDS)
        self.bot = bot
        self.profile = profile
        self.address = discord.ui.TextInput(label="Gmail address", max_length=100)
        self.password = discord.ui.TextInput(label="App password (16 characters)", max_length=40)
        self.add_item(self.address)
        self.add_item(self.password)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        try:
            username = validate_email(self.address.value)
            password = normalize_app_password(self.password.value)
        except ValueError as error:
            await interaction.response.send_message(f"Not saved: {error}", ephemeral=True)
            return
        account = SiteAccount(
            site=SMTP_SITE, username=username, password=password, host=GMAIL_HOST, port=GMAIL_PORT
        )
        # The login check blocks on the network, so defer before it and answer via the followup.
        await interaction.response.defer()
        try:
            await asyncio.to_thread(check_smtp_login, account, self.bot.settings.request_timeout_seconds)
        except (NeedsUserError, ApplyFailedError) as error:
            await interaction.followup.send(str(error), ephemeral=True)
            return
        await asyncio.to_thread(self.bot.apply_store.save_account, self.profile.id, account)
        logger.info("Linked email account for profile=%s", self.profile.id)
        linked = await asyncio.to_thread(self.bot.apply_store.account_sites, self.profile.id)
        await interaction.edit_original_response(
            content="Email linked.", **accounts_panel_message(self.bot, self.profile, linked)
        )
