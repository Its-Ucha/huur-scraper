"""Pure builders for application result messages and the application list."""

from __future__ import annotations

import discord

from src.apply.models import (
    AWAITING_USER,
    CANCELLED,
    FAILED,
    QUEUED,
    SUBMISSION_UNKNOWN,
    SUBMITTED,
    SUBMITTING,
    Application,
    ApplyResult,
)
from src.notify.discord_notifier import DESCRIPTION_LIMIT, TITLE_LIMIT, truncate

STATE_LABELS: dict[str, str] = {
    QUEUED: "Queued",
    SUBMITTING: "Sending",
    SUBMITTED: "Applied",
    AWAITING_USER: "Needs you",
    FAILED: "Failed",
    SUBMISSION_UNKNOWN: "Unclear",
    CANCELLED: "Dismissed",
}
STATE_COLORS: dict[str, discord.Color] = {
    SUBMITTED: discord.Color.green(),
    AWAITING_USER: discord.Color.gold(),
    FAILED: discord.Color.red(),
    SUBMISSION_UNKNOWN: discord.Color.orange(),
}
PREVIEW_LIMIT = 1000


def _result_view(application: Application, state: str):
    # Imported here: apply_actions imports this module.
    from src.bot.apply_actions import ApplicationButton

    if state in (FAILED, AWAITING_USER):
        actions = ("retry", "dismiss")
    elif state == SUBMISSION_UNKNOWN:
        actions = ("sent", "notsent")
    else:
        return None
    view = discord.ui.View(timeout=None)
    for action in actions:
        view.add_item(ApplicationButton(action, application.id))
    return view


def build_apply_result_message(application: Application, result: ApplyResult, listing_title: str) -> dict:
    state = result.state
    label = STATE_LABELS.get(state, state)
    description = result.detail
    if state == CANCELLED and result.preview:
        preview = result.preview.replace("```", "'''")
        description = f"{description}\n```\n{preview[:PREVIEW_LIMIT]}\n```".strip()
    embed = discord.Embed(
        title=truncate(f"{label}: {listing_title}", TITLE_LIMIT),
        description=truncate(description, DESCRIPTION_LIMIT),
        color=STATE_COLORS.get(state, discord.Color.light_grey()),
    )
    return {"embed": embed, "view": _result_view(application, state)}


def build_applications_embed(rows: list[tuple[Application, str]]) -> discord.Embed:
    if rows:
        lines = [
            f"**{STATE_LABELS.get(app.state, app.state)}** · {title} · {app.updated_at[:10]}"
            for app, title in rows
        ]
        description = "\n".join(lines)
    else:
        description = "No applications yet."
    return discord.Embed(
        title="Your applications", description=truncate(description, DESCRIPTION_LIMIT), color=discord.Color.blurple()
    )


def format_adapter_status(rows) -> str:
    if not rows:
        return "No apply adapters configured."
    return "\n".join(
        f"{source} · {adapter} · {'enabled' if enabled else 'disabled'} in config · "
        f"{'auto-disabled' if auto_disabled else 'ok'} · streak {streak}"
        for source, adapter, enabled, auto_disabled, streak in rows
    )
