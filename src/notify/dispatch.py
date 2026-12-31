from __future__ import annotations

import datetime as dt
import logging
from collections.abc import Sequence
from dataclasses import dataclass, field

from src.filtering.rules import MatchResult, evaluate_listing
from src.filtering.twins import same_home
from src.models.listing import Listing
from src.models.mark import MARK_STATES, NOT_INTERESTED, ListingMark
from src.models.profile import Profile
from src.notify.base import ChannelUnavailableError, Notifier
from src.storage.sqlite_store import SQLiteStore


logger = logging.getLogger(__name__)

SEEN_HOME_WINDOW = dt.timedelta(days=60)


@dataclass
class DispatchSummary:
    sent: int = 0
    failed: int = 0
    paused_profile_ids: list[int] = field(default_factory=list)


def stale_window(interval_minutes: int, slowest_source_seconds: int = 0) -> dt.timedelta:
    # Long enough that one failed scrape doesn't drop a source's listings, also
    # for sources whose min_interval_seconds makes them run less often than the cycle.
    period = max(dt.timedelta(minutes=interval_minutes), dt.timedelta(seconds=slowest_source_seconds))
    return 3 * period


def is_current(listing: Listing, now: dt.datetime, stale_after: dt.timedelta) -> bool:
    if not listing.is_available or not listing.last_seen_at:
        return False
    return dt.datetime.fromisoformat(listing.last_seen_at) >= now - stale_after


def find_matches(
    candidates: list[tuple[str, Listing]], profile: Profile
) -> list[tuple[str, Listing, MatchResult]]:
    matches = []
    for key, listing in candidates:
        match = evaluate_listing(listing, profile)
        if match.is_hard_match or match.is_close_match:
            matches.append((key, listing, match))
    return matches


def fill_previous_rents(store: SQLiteStore, candidates: list[tuple[str, Listing]]) -> None:
    # Only the newest row of a ref knows its predecessor; older rows would show a wrong "was".
    newest: dict[str, Listing] = {}
    for _, listing in candidates:
        current = newest.get(listing.ref())
        if current is None or (listing.last_seen_at or "") >= (current.last_seen_at or ""):
            newest[listing.ref()] = listing
    previous_rents = store.previous_rents(newest)
    for ref, listing in newest.items():
        listing.previous_rent = previous_rents.get(ref)


def homes_seen_by(store: SQLiteStore, profile: Profile, now: dt.datetime) -> list[Listing]:
    """Homes the profile was alerted about in the last SEEN_HOME_WINDOW, plus every marked listing.

    The time limit lets a home that is re-let months later through another agency alert again.
    """
    since = (now - SEEN_HOME_WINDOW).isoformat()
    return store.get_alerted_listings(profile.id, since=since) + store.get_latest_marked_listings(profile.id)


def dispatch(
    store: SQLiteStore,
    profiles: Sequence[Profile],
    notifier: Notifier,
    now: dt.datetime,
    stale_after: dt.timedelta,
    record: bool = True,
) -> DispatchSummary:
    """Send every current match a profile hasn't received yet.

    With record=False (CLI dry run) nothing is written, so the bot still sends them later.
    """
    summary = DispatchSummary()
    active = [profile for profile in profiles if not profile.paused]
    if not active:
        return summary
    candidates = store.get_dispatch_candidates(seen_since=(now - stale_after).isoformat())
    if not candidates:
        return summary
    fill_previous_rents(store, candidates)

    for profile in active:
        already_sent = store.get_alerted_keys(profile.id) if record else set()
        marks = store.get_marks(profile.id)
        seen_homes: list[Listing] | None = None
        for key, listing, match in find_matches(candidates, profile):
            if key in already_sent:
                continue
            mark = marks.get(listing.ref())
            if mark is not None and mark.state == NOT_INTERESTED:
                if record:
                    store.record_alert(profile.id, key, now.isoformat())
                continue
            if seen_homes is None:
                seen_homes = homes_seen_by(store, profile, now)
            if any(same_home(listing, other) for other in seen_homes):
                logger.info("Profile=%s listing=%s is a twin of a seen home; skipped", profile.id, listing.ref())
                if record:
                    store.record_alert(profile.id, key, now.isoformat())
                continue
            try:
                notifier.notify_listing(profile, listing, match, mark)
            except ChannelUnavailableError as error:
                logger.warning("Profile=%s channel unavailable: %s", profile.id, error)
                if record:
                    store.set_profile_paused(profile.id, True)
                    notifier.notify_ops(
                        f"[PROFILE_ERROR] <@{profile.owner_user_id}>'s channel is unavailable; profile paused"
                    )
                summary.paused_profile_ids.append(profile.id)
                break
            except Exception:  # noqa: BLE001
                # Not recorded, so the next dispatch retries it.
                logger.exception("Sending listing=%s to profile=%s failed", key, profile.id)
                summary.failed += 1
                continue
            if record:
                store.record_alert(profile.id, key, now.isoformat())
            seen_homes.append(listing)
            summary.sent += 1

    logger.info(
        "Dispatch profiles=%d sent=%d failed=%d paused=%s",
        len(active),
        summary.sent,
        summary.failed,
        summary.paused_profile_ids,
    )
    return summary


def recent_matches(
    store: SQLiteStore,
    profile: Profile,
    now: dt.datetime,
    stale_after: dt.timedelta,
    limit: int,
    status: str = "new",
) -> list[tuple[Listing, ListingMark | None]]:
    if status in MARK_STATES:
        # Marked listings are shown even after they went offline or stopped matching.
        return store.get_marked_listings(profile.id, status)[:limit]
    marks = store.get_marks(profile.id)
    candidates = store.get_dispatch_candidates(seen_since=(now - stale_after).isoformat())
    entries = [(listing, marks.get(listing.ref())) for _, listing, _ in find_matches(candidates, profile)]
    if status == "new":
        entries = [(listing, mark) for listing, mark in entries if mark is None]
    return list(reversed(entries))[:limit]
