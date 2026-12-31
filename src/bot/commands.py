import asyncio
import datetime as dt
import logging

import discord
from discord import app_commands

from src.bot.account_views import accounts_panel_message
from src.bot.applicant_views import applicant_panel_message
from src.bot.apply_embeds import build_applications_embed, format_adapter_status
from src.bot.checks import is_control_user, parse_sources
from src.bot.client import CycleBusyError, HuurBot
from src.bot.embeds import (
    LISTINGS_EMPTY_TEXTS,
    LISTINGS_TITLES,
    build_listings_embed,
    listing_marker,
    build_no_profile_embed,
    build_profiles_list_embed,
    build_status_embed,
    build_summary_embed,
)
from src.bot.profile_views import CreateProfileView, panel_message
from src.notify.dispatch import is_current, recent_matches
from src.policy.risk_policy import SourceMode
from src.scrapers.factories import REGISTRY_FILE, SOURCE_FACTORIES
from src.scrapers.registry import load_source_policies
from src.scrapers.runner import reenable_source, source_block_states


# No `from __future__ import annotations` here: discord.py inspects slash-command
# parameter annotations at decoration time, and these handlers are nested functions.

logger = logging.getLogger(__name__)


def register_commands(bot: HuurBot) -> None:
    tree = bot.tree

    async def ensure_control(interaction: discord.Interaction) -> bool:
        role_ids = [role.id for role in getattr(interaction.user, "roles", [])]
        if is_control_user(interaction.user.id, role_ids, bot.settings):
            return True
        await interaction.response.send_message(
            "You're not allowed to use this command.", ephemeral=True
        )
        return False

    @tree.command(name="listings", description="Show listings that match your profile")
    @app_commands.describe(
        limit="How many listings to show (1-25)",
        status="Which listings to show (default: new ones you haven't marked)",
    )
    @app_commands.choices(
        status=[
            app_commands.Choice(name="New (not marked yet)", value="new"),
            app_commands.Choice(name="Applied", value="applied"),
            app_commands.Choice(name="Not interested", value="not_interested"),
            app_commands.Choice(name="All current matches", value="all"),
        ]
    )
    async def listings(
        interaction: discord.Interaction,
        limit: app_commands.Range[int, 1, 25] = 10,
        status: str = "new",
    ) -> None:
        await interaction.response.defer(ephemeral=True, thinking=True)
        profile = await asyncio.to_thread(bot.store.get_profile, interaction.user.id)
        if profile is None:
            await interaction.followup.send(
                "You don't have a profile yet. Run /profile to create one.", ephemeral=True
            )
            return
        now = dt.datetime.now(tz=dt.timezone.utc)
        entries = await asyncio.to_thread(
            recent_matches, bot.store, profile, now, bot.stale_after, limit, status
        )
        embed = build_listings_embed(
            [listing.to_record() for listing, _ in entries],
            empty_text=LISTINGS_EMPTY_TEXTS[status],
            title=LISTINGS_TITLES[status],
            markers=[
                listing_marker(mark, not is_current(listing, now, bot.stale_after))
                for listing, mark in entries
            ],
        )
        await interaction.followup.send(embed=embed, ephemeral=True)

    @tree.command(name="status", description="Show scheduler state and the last run per source")
    async def status(interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=True, thinking=True)
        rows = await asyncio.to_thread(bot.store.get_latest_source_runs)
        profiles = await asyncio.to_thread(bot.store.list_profiles)
        active = sum(1 for profile in profiles if not profile.paused)
        next_run = bot.scrape_loop.next_iteration if bot.scrape_loop.is_running() else None

        def load_states() -> dict[str, str]:
            names = [policy.name for policy in load_source_policies(REGISTRY_FILE)]
            return source_block_states(bot.store, names, dt.datetime.now(dt.timezone.utc))

        source_states = await asyncio.to_thread(load_states)
        embed = build_status_embed(
            bot.paused,
            bot.cycle_running,
            next_run,
            bot.last_cycle_at,
            rows,
            (active, len(profiles)),
            source_states=source_states,
            apply_line=bot.apply_status_line(),
        )
        await interaction.followup.send(embed=embed, ephemeral=True)

    @tree.command(name="profile", description="Create or edit your search profile")
    async def profile(interaction: discord.Interaction) -> None:
        # Acknowledge first: the DB read can be slow while a scrape cycle is writing,
        # and Discord drops interactions that aren't answered within 3 seconds.
        await interaction.response.defer(ephemeral=True, thinking=True)
        existing = await asyncio.to_thread(bot.store.get_profile, interaction.user.id)
        if existing is None:
            await interaction.followup.send(
                embed=build_no_profile_embed(),
                view=CreateProfileView(bot, interaction.user.id),
                ephemeral=True,
            )
            return
        await interaction.followup.send(ephemeral=True, **panel_message(bot, existing))

    @tree.command(name="profiles", description="List everyone's search profiles")
    async def profiles(interaction: discord.Interaction) -> None:
        if not await ensure_control(interaction):
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        rows = await asyncio.to_thread(bot.store.list_profiles)
        await interaction.followup.send(embed=build_profiles_list_embed(rows), ephemeral=True)

    @tree.command(name="scrape", description="Run a scrape cycle now")
    @app_commands.describe(sources="Comma-separated source names (default: all)")
    async def scrape(interaction: discord.Interaction, sources: str = "") -> None:
        if not await ensure_control(interaction):
            return
        selected, unknown = parse_sources(sources, SOURCE_FACTORIES.keys())
        if unknown:
            known = ", ".join(sorted(SOURCE_FACTORIES))
            await interaction.response.send_message(
                f"Unknown source(s): {', '.join(unknown)}. Known: {known}", ephemeral=True
            )
            return
        if bot.notifier is None:
            await interaction.response.send_message("Bot is still starting up.", ephemeral=True)
            return

        await interaction.response.defer(thinking=True)
        try:
            summary = await bot.run_cycle(selected)
        except CycleBusyError:
            await interaction.followup.send("A scrape cycle is already running. Try again shortly.")
            return
        if summary is None:
            await interaction.followup.send(
                "The scrape cycle failed. Check the ops channel or container logs."
            )
            return
        await interaction.followup.send(embed=build_summary_embed(summary))

    @tree.command(name="pause", description="Pause scheduled scraping")
    async def pause(interaction: discord.Interaction) -> None:
        if not await ensure_control(interaction):
            return
        bot.set_paused(True)
        logger.info("Paused by user=%s", interaction.user.id)
        await interaction.response.send_message(
            "Scheduled scraping paused. `/scrape` still works.", ephemeral=True
        )

    @tree.command(name="resume", description="Resume scheduled scraping")
    async def resume(interaction: discord.Interaction) -> None:
        if not await ensure_control(interaction):
            return
        bot.set_paused(False)
        logger.info("Resumed by user=%s", interaction.user.id)
        await interaction.response.send_message("Scheduled scraping resumed.", ephemeral=True)

    @tree.command(name="source-enable", description="Re-enable a source that was disabled or cooling down")
    @app_commands.describe(source="Source name, e.g. wobeco")
    async def source_enable(interaction: discord.Interaction, source: str) -> None:
        if not await ensure_control(interaction):
            return
        await interaction.response.defer(ephemeral=True, thinking=True)

        def apply() -> str:
            known = [
                policy.name
                for policy in load_source_policies(REGISTRY_FILE)
                if policy.mode == SourceMode.SCRAPE
            ]
            name = source.strip().lower()
            if name not in known:
                return f"Unknown source. Known: {', '.join(known)}"
            reenable_source(bot.store, name, dt.datetime.now(dt.timezone.utc))
            logger.info("source-enable source=%s user=%s", name, interaction.user.id)
            return f"Re-enabled {name}."

        message = await asyncio.to_thread(apply)
        await interaction.followup.send(message, ephemeral=True)

    async def apply_profile(interaction: discord.Interaction):
        """Shared gate for the apply commands; returns the profile, or None after replying."""
        await interaction.response.defer(ephemeral=True, thinking=True)
        reason = bot.apply_service.disabled_reason()
        if reason is not None:
            await interaction.followup.send(reason, ephemeral=True)
            return None
        if not bot.apply_service.user_allowed(interaction.user.id):
            await interaction.followup.send("Applying isn't switched on for you.", ephemeral=True)
            return None
        profile = await asyncio.to_thread(bot.store.get_profile, interaction.user.id)
        if profile is None:
            await interaction.followup.send(embed=build_no_profile_embed(), ephemeral=True)
            return None
        return profile

    @tree.command(name="applicant", description="Set the details used when applying for you")
    async def applicant(interaction: discord.Interaction) -> None:
        profile = await apply_profile(interaction)
        if profile is None:
            return
        details = await asyncio.to_thread(bot.apply_store.get_applicant, profile.id)
        linked = await asyncio.to_thread(bot.apply_store.account_sites, profile.id)
        await interaction.followup.send(
            ephemeral=True, **applicant_panel_message(bot, profile, details, linked)
        )

    @tree.command(name="accounts", description="Link the email and site accounts used when applying")
    async def accounts(interaction: discord.Interaction) -> None:
        profile = await apply_profile(interaction)
        if profile is None:
            return
        linked = await asyncio.to_thread(bot.apply_store.account_sites, profile.id)
        await interaction.followup.send(ephemeral=True, **accounts_panel_message(bot, profile, linked))

    @tree.command(name="applications", description="Show your latest applications")
    async def applications(interaction: discord.Interaction) -> None:
        profile = await apply_profile(interaction)
        if profile is None:
            return
        apps = await asyncio.to_thread(bot.apply_store.list_applications, profile.id, 10)
        rows = []
        for application in apps:
            listing = await asyncio.to_thread(bot.store.get_latest_listing, application.listing_ref)
            title = listing.title if listing is not None and listing.title else application.listing_ref
            rows.append((application, title))
        await interaction.followup.send(embed=build_applications_embed(rows), ephemeral=True)

    @tree.command(name="apply-adapters", description="Show or re-enable the apply adapters")
    @app_commands.describe(enable="Source to re-enable after it was switched off automatically")
    async def apply_adapters(interaction: discord.Interaction, enable: str = "") -> None:
        if not await ensure_control(interaction):
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        service = bot.apply_service
        source = enable.strip()
        if not source:
            rows = await asyncio.to_thread(service.status_rows)
            await interaction.followup.send(format_adapter_status(rows), ephemeral=True)
            return
        known = service.configured_sources()
        if source not in known:
            await interaction.followup.send(
                f"Unknown source. Known: {', '.join(known) or 'none'}", ephemeral=True
            )
            return
        await asyncio.to_thread(service.enable, source)
        logger.info("Apply re-enabled for source=%s by user=%s", source, interaction.user.id)
        await interaction.followup.send(f"Re-enabled applying for {source}.", ephemeral=True)
