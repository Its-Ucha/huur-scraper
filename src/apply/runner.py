from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from src.apply.base import ApplyContext, ApplyFailedError, NeedsUserError
from src.apply.models import (
    AWAITING_USER,
    CANCELLED,
    FAILED,
    QUEUED,
    SUBMITTED,
    SUBMITTING,
    SUBMISSION_UNKNOWN,
    ApplyResult,
)
from src.config import Settings
from src.storage.apply_store import ApplyStore
from src.storage.sqlite_store import SQLiteStore

if TYPE_CHECKING:
    from src.apply.service import ApplyService

LOGGER = logging.getLogger(__name__)

UNKNOWN_DETAIL = "May or may not have been sent; check the site"
NOT_QUEUED_DETAIL = "Not queued"
NOT_FOUND_DETAIL = "Application not found"


def run_application(
    application_id: int,
    *,
    store: SQLiteStore,
    apply_store: ApplyStore,
    service: "ApplyService",
    settings: Settings,
) -> ApplyResult:
    application = apply_store.get_application(application_id)
    if application is None:
        return ApplyResult(FAILED, NOT_FOUND_DETAIL)
    if application.state != QUEUED:
        return ApplyResult(application.state, NOT_QUEUED_DETAIL)

    source = application.listing_ref.split(":", 1)[0]
    adapter_name = application.adapter

    def finish(
        state: str, detail: str, preview: str | None = None, *, adapter_ran: bool = True
    ) -> ApplyResult:
        apply_store.transition(application_id, state, detail=detail)
        # Only adapter outcomes count toward the auto-disable streak; an early exit
        # (listing gone, applying off, setup missing) says nothing about the adapter.
        auto_disabled = bool(service.record_outcome(source, state)) if adapter_ran else False
        LOGGER.info(
            "apply application_id=%s source=%s adapter=%s state=%s",
            application_id, source, adapter_name, state,
        )
        return ApplyResult(state, detail, preview, auto_disabled)

    listing = store.get_latest_listing(application.listing_ref)
    if listing is None:
        return finish(FAILED, "Listing no longer stored", adapter_ran=False)

    profile = store.get_profile_by_id(application.profile_id)
    if profile is None or not service.available(source, profile.owner_user_id):
        return finish(FAILED, "Applying isn't available for this site right now", adapter_ran=False)

    adapter = service.build_adapter(source)
    applicant = apply_store.get_applicant(profile.id)
    missing = applicant.missing(adapter.required_fields) if applicant is not None else None
    if applicant is None or missing:
        fields = ", ".join(missing) if missing else "all fields"
        return finish(AWAITING_USER, f"Fill in with /applicant: {fields}", adapter_ran=False)

    account = None
    if adapter.account_site:
        account = apply_store.get_account(profile.id, adapter.account_site)
        if account is None:
            return finish(
                AWAITING_USER, f"Link your {adapter.account_site} account with /accounts", adapter_ran=False
            )

    dry_run = settings.apply_dry_run
    ctx = ApplyContext(
        listing=listing,
        applicant=applicant,
        account=account,
        options=service.options(source),
        settings=settings,
        dry_run=dry_run,
        on_submitting=lambda: apply_store.transition(application_id, SUBMITTING),
    )
    try:
        outcome = adapter.apply(ctx)
    except Exception as error:
        if ctx.submitting:
            return finish(SUBMISSION_UNKNOWN, UNKNOWN_DETAIL)
        if isinstance(error, NeedsUserError):
            return finish(AWAITING_USER, str(error))
        if isinstance(error, ApplyFailedError) and str(error):
            return finish(FAILED, str(error))
        return finish(FAILED, f"Unexpected error ({type(error).__name__})")

    if dry_run:
        return finish(CANCELLED, "Dry run: nothing was sent", outcome.preview)
    if ctx.submitting:
        return finish(SUBMITTED, outcome.detail)
    return finish(FAILED, "Adapter returned without submitting")
