from __future__ import annotations

import asyncio
import logging
from dataclasses import replace
from typing import Callable

import discord

from src.apply.models import Applicant
from src.bot.apply_checks import (
    NOT_SET,
    mask,
    parse_birth_date,
    parse_household,
    parse_income,
    validate_email,
)
from src.bot.profile_views import GONE_TEXT, OwnerView, VIEW_TIMEOUT_SECONDS

logger = logging.getLogger(__name__)

MASKED_FIELDS = (
    ("full_name", "Name"),
    ("email", "Email"),
    ("phone", "Phone"),
    ("date_of_birth", "Date of birth"),
    ("current_city", "Current city"),
    ("household_size", "Household size"),
    ("employment_type", "Employment"),
    ("employer", "Employer"),
    ("gross_monthly_income", "Gross monthly income"),
)
PRESENCE_FIELDS = (("motivation", "Motivation"), ("signature", "Signature"))


def ready_sources(bot, linked: set[str], applicant: Applicant | None) -> list[str]:
    applicant = applicant or Applicant()
    ready = []
    for source in bot.apply_service.configured_sources():
        adapter = bot.apply_service.adapter_class(source)
        if applicant.missing(adapter.required_fields):
            continue
        if adapter.account_site and adapter.account_site not in linked:
            continue
        ready.append(source)
    return ready


def applicant_panel_message(bot, profile, applicant: Applicant | None, linked: set[str]) -> dict:
    """`linked` is the profile's account sites, fetched by the async caller (no DB access here)."""
    current = applicant or Applicant()
    lines = [f"**{label}:** {mask(getattr(current, name))}" for name, label in MASKED_FIELDS]
    lines += [
        f"**{label}:** {'set' if getattr(current, name) else NOT_SET}" for name, label in PRESENCE_FIELDS
    ]
    ready = ready_sources(bot, linked, applicant)
    embed = discord.Embed(
        title="Your applicant details",
        description="\n".join(lines),
        colour=discord.Colour.blurple(),
    )
    embed.add_field(name="Ready to apply", value=", ".join(ready) if ready else "none yet", inline=False)
    return {"embed": embed, "view": ApplicantPanel(bot, profile)}


class ApplicantPanel(OwnerView):
    def __init__(self, bot, profile) -> None:
        super().__init__(bot, profile.owner_user_id)
        self.profile = profile

    async def _open(self, interaction: discord.Interaction, modal_class) -> None:
        profile = self.current_profile()
        if profile is None:
            await interaction.response.edit_message(content=GONE_TEXT, embed=None, view=None)
            return
        applicant = await asyncio.to_thread(self.bot.apply_store.get_applicant, profile.id)
        await interaction.response.send_modal(modal_class(self.bot, profile, applicant))

    @discord.ui.button(label="Personal", style=discord.ButtonStyle.primary)
    async def personal(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await self._open(interaction, PersonalModal)

    @discord.ui.button(label="Situation", style=discord.ButtonStyle.primary)
    async def situation(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await self._open(interaction, SituationModal)

    @discord.ui.button(label="Motivation", style=discord.ButtonStyle.primary)
    async def motivation(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await self._open(interaction, MotivationModal)

    @discord.ui.button(label="Delete my applicant data", style=discord.ButtonStyle.danger)
    async def delete(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        profile = self.current_profile()
        if profile is None:
            await interaction.response.edit_message(content=GONE_TEXT, embed=None, view=None)
            return
        await interaction.response.edit_message(
            content="Delete your applicant details and all linked accounts? This cannot be undone.",
            embed=None,
            view=ConfirmDeleteApplicantView(self.bot, profile),
        )


class ConfirmDeleteApplicantView(OwnerView):
    def __init__(self, bot, profile) -> None:
        super().__init__(bot, profile.owner_user_id)
        self.profile = profile

    @discord.ui.button(label="Yes, delete", style=discord.ButtonStyle.danger)
    async def confirm(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        # Answer before the DB work: Discord drops an interaction not answered within 3 seconds.
        await interaction.response.defer()
        await asyncio.to_thread(self.bot.apply_store.delete_applicant_data, self.profile.id)
        logger.info("Deleted applicant data of profile=%s", self.profile.id)
        linked = await asyncio.to_thread(self.bot.apply_store.account_sites, self.profile.id)
        await interaction.edit_original_response(
            content="Applicant data deleted.", **applicant_panel_message(self.bot, self.profile, None, linked)
        )
        self.stop()

    @discord.ui.button(label="Cancel", style=discord.ButtonStyle.secondary)
    async def cancel(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        applicant = await asyncio.to_thread(self.bot.apply_store.get_applicant, self.profile.id)
        linked = await asyncio.to_thread(self.bot.apply_store.account_sites, self.profile.id)
        await interaction.response.edit_message(
            content=None, **applicant_panel_message(self.bot, self.profile, applicant, linked)
        )
        self.stop()


class ApplicantModal(discord.ui.Modal):
    """Merges its fields into the stored applicant, so one modal never wipes another's fields."""

    def __init__(self, bot, profile, applicant: Applicant | None, title: str) -> None:
        super().__init__(title=title, timeout=VIEW_TIMEOUT_SECONDS)
        self.bot = bot
        self.profile = profile
        self.applicant = applicant

    def _input(self, label: str, field: str, max_length: int, paragraph: bool = False, placeholder=None):
        value = getattr(self.applicant, field, None) if self.applicant else None
        item = discord.ui.TextInput(
            label=label,
            default=None if value is None else str(value),
            required=False,
            max_length=max_length,
            style=discord.TextStyle.paragraph if paragraph else discord.TextStyle.short,
            placeholder=placeholder,
        )
        self.add_item(item)
        return item

    def collect(self) -> dict:
        raise NotImplementedError

    async def on_submit(self, interaction: discord.Interaction) -> None:
        try:
            values = self.collect()
        except ValueError as error:
            await interaction.response.send_message(f"Not saved: {error}", ephemeral=True)
            return
        # Answer before the DB work: Discord drops an interaction not answered within 3 seconds.
        await interaction.response.defer()
        store = self.bot.apply_store
        current = await asyncio.to_thread(store.get_applicant, self.profile.id)
        updated = replace(current or Applicant(), **values)
        await asyncio.to_thread(store.save_applicant, self.profile.id, updated)
        linked = await asyncio.to_thread(store.account_sites, self.profile.id)
        await interaction.edit_original_response(
            content="Saved.", **applicant_panel_message(self.bot, self.profile, updated, linked)
        )


def _text(item: discord.ui.TextInput) -> str | None:
    value = item.value.strip()
    return value or None


def _parsed(item: discord.ui.TextInput, parse: Callable):
    value = _text(item)
    return None if value is None else parse(value)


class PersonalModal(ApplicantModal):
    def __init__(self, bot, profile, applicant: Applicant | None) -> None:
        super().__init__(bot, profile, applicant, "Personal details")
        self.full_name = self._input("Full name", "full_name", 100)
        self.email = self._input("Email", "email", 100)
        self.phone = self._input("Phone", "phone", 30)
        self.date_of_birth = self._input("Date of birth (dd-mm-yyyy)", "date_of_birth", 10)
        self.current_city = self._input("Current city", "current_city", 60)

    def collect(self) -> dict:
        return {
            "full_name": _text(self.full_name),
            "email": _parsed(self.email, validate_email),
            "phone": _text(self.phone),
            "date_of_birth": _parsed(self.date_of_birth, parse_birth_date),
            "current_city": _text(self.current_city),
        }


class SituationModal(ApplicantModal):
    def __init__(self, bot, profile, applicant: Applicant | None) -> None:
        super().__init__(bot, profile, applicant, "Your situation")
        self.household_size = self._input("Household size", "household_size", 2)
        self.employment_type = self._input("Employment type", "employment_type", 60)
        self.employer = self._input("Employer", "employer", 100)
        self.gross_monthly_income = self._input("Gross monthly income (€)", "gross_monthly_income", 12)

    def collect(self) -> dict:
        return {
            "household_size": _parsed(self.household_size, parse_household),
            "employment_type": _text(self.employment_type),
            "employer": _text(self.employer),
            "gross_monthly_income": _parsed(self.gross_monthly_income, parse_income),
        }


class MotivationModal(ApplicantModal):
    def __init__(self, bot, profile, applicant: Applicant | None) -> None:
        super().__init__(bot, profile, applicant, "Motivation")
        self.motivation = self._input(
            "Motivation", "motivation", 1500, paragraph=True, placeholder="Use {address}, {price}, {link}"
        )
        self.signature = self._input("Signature", "signature", 300, paragraph=True)

    def collect(self) -> dict:
        return {"motivation": _text(self.motivation), "signature": _text(self.signature)}
