from __future__ import annotations

import datetime as dt
import json
import logging
from dataclasses import dataclass, field
from pathlib import Path

from src.config import Settings
from src.notify.base import Notifier
from src.policy.risk_policy import is_collection_allowed
from src.scrapers.base import NotModifiedError, SourceBlockedError
from src.scrapers.blocks import DISABLE_AFTER_403, cooldown_seconds, trailing_count
from src.scrapers.quiet import effective_min_interval
from src.scrapers.registry import load_source_policies
from src.scrapers.scope import SearchScope
from src.storage.sqlite_store import SQLiteStore


logger = logging.getLogger(__name__)

FAILED_STATUSES = ("blocked", "error")
# Vb&t's API goes down for ~20 minutes around the top of every hour, so an
# error is only announced once a source has been failing for longer than that.
ERROR_ALERT_AFTER = dt.timedelta(minutes=45)
# run_at is written when a source finishes, so cycle-to-cycle gaps jitter by
# the scrape duration. Without slack a 20-minute source on a 10-minute cycle
# would often wait 30 minutes.
INTERVAL_GRACE = dt.timedelta(seconds=60)
PRUNE_EVERY = dt.timedelta(hours=24)
PRUNE_KEEP = dt.timedelta(days=30)
FULL_READ_EVERY = dt.timedelta(hours=6)
DISABLED_DETAILS = "disabled (403)"


@dataclass
class SourceResult:
    name: str
    status: str
    listings: int = 0
    changed: int = 0
    details: str = ""


@dataclass
class RunSummary:
    results: list[SourceResult] = field(default_factory=list)
    # Set by the caller after dispatching; the runner itself never alerts.
    alerted: int = 0


def _now() -> str:
    return dt.datetime.now(tz=dt.timezone.utc).isoformat()


def _streak_age(streak: list[tuple[str, str, str]], until: str) -> dt.timedelta:
    return dt.datetime.fromisoformat(until) - dt.datetime.fromisoformat(streak[0][0])


def _failure_was_announced(streak: list[tuple[str, str, str]]) -> bool:
    """Whether the failure streak ending in the previous run produced an ops alert."""
    if not streak:
        return False
    if any(status == "blocked" for _, status, _details in streak):
        return True
    return _streak_age(streak, streak[-1][0]) >= ERROR_ALERT_AFTER


def _cooldown_until(store: SQLiteStore, name: str, now: dt.datetime) -> dt.datetime | None:
    value = store.get_state(f"source_cooldown_until:{name}")
    if not value:
        return None
    try:
        until = dt.datetime.fromisoformat(value)
    except ValueError:
        return None
    if until.tzinfo is None:
        return None  # a naive value cannot be compared with now; treat it as no cool-down
    return until if until > now else None


def _cooldown_details(until: dt.datetime) -> str:
    return f"cooling down until {until.astimezone(dt.timezone.utc).strftime('%H:%M')} UTC"


def source_block_states(store: SQLiteStore, names: list[str], now: dt.datetime) -> dict[str, str]:
    """Sources among `names` that are disabled or cooling down, with the text to show for them."""
    states: dict[str, str] = {}
    for name in names:
        if store.get_state(f"source_disabled:{name}") == "1":
            states[name] = DISABLED_DETAILS
            continue
        until = _cooldown_until(store, name, now)
        if until is not None:
            states[name] = _cooldown_details(until)
    return states


def _prune_old_runs(store: SQLiteStore, now: dt.datetime) -> None:
    try:
        last = store.get_state("source_runs_pruned_at")
        if last:
            try:
                if now - dt.datetime.fromisoformat(last) < PRUNE_EVERY:
                    return
            except ValueError:
                pass  # unreadable marker: prune and rewrite it
        deleted = store.prune_source_runs((now - PRUNE_KEEP).isoformat())
        store.set_state("source_runs_pruned_at", now.isoformat())
        logger.info("Pruned %d old source_runs rows", deleted)
    except Exception:  # noqa: BLE001
        logger.exception("Pruning source_runs failed")


def _full_read_due(full_read_at: str | None, now: dt.datetime) -> bool:
    if not full_read_at:
        return True
    try:
        return now - dt.datetime.fromisoformat(full_read_at) > FULL_READ_EVERY
    except (ValueError, TypeError):  # unparsable, or naive and so not comparable with now
        return True


def _read_validators(store: SQLiteStore, name: str) -> dict[str, dict[str, str]]:
    try:
        value = json.loads(store.get_state(f"source_validators:{name}") or "{}")
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def reenable_source(store: SQLiteStore, name: str, now: dt.datetime) -> None:
    """Clear a source's disabled flag and cool-down; blocks before `now` no longer count."""
    store.set_state(f"source_disabled:{name}", "0")
    store.set_state(f"source_cooldown_until:{name}", "")
    store.set_state(f"source_enabled_at:{name}", now.isoformat())


def _wait_remaining(last_attempt: str | None, min_interval_seconds: int, now: str) -> dt.timedelta | None:
    """How long until a source may run again, or None if it may run now."""
    if last_attempt is None:
        return None
    elapsed = dt.datetime.fromisoformat(now) - dt.datetime.fromisoformat(last_attempt)
    remaining = dt.timedelta(seconds=min_interval_seconds) - elapsed
    return remaining if remaining > INTERVAL_GRACE else None


def run_all_sources(
    settings: Settings,
    store: SQLiteStore,
    source_factories: dict[str, callable],
    registry_file: Path,
    notifier: Notifier,
    selected_sources: set[str] | None = None,
    scope: SearchScope | None = None,
) -> RunSummary:
    policies = load_source_policies(registry_file)
    # Ops alerts fire only when a source's status changes, so a source that stays
    # broken does not post on every cycle. Errors are announced once a source has
    # been failing for ERROR_ALERT_AFTER, so short outages stay quiet.
    failure_streaks = store.get_failure_streaks()
    last_attempts = store.get_last_attempts()
    latest_runs = {row["source_site"]: (row["status"], row["details"]) for row in store.get_latest_source_runs()}
    summary = RunSummary()
    _prune_old_runs(store, dt.datetime.fromisoformat(_now()))
    logger.info("Loaded %d source policies from %s", len(policies), registry_file)

    for policy in policies:
        logger.info("Evaluating source=%s mode=%s", policy.name, policy.mode.value)
        if selected_sources and policy.name not in selected_sources:
            logger.info("Skipping source=%s because it is not selected", policy.name)
            continue

        if not is_collection_allowed(policy):
            logger.info("Skipping source=%s due to policy mode=%s", policy.name, policy.mode.value)
            # Only on change: the same skipped row every cycle would bury real runs.
            skipped_details = f"mode={policy.mode.value}"
            if latest_runs.get(policy.name) != ("skipped", skipped_details):
                store.write_source_run(
                    source_site=policy.name,
                    run_at=_now(),
                    status="skipped",
                    details=skipped_details,
                )
            continue

        factory = source_factories.get(policy.name)
        if factory is None:
            logger.warning("No adapter for source=%s", policy.name)
            store.write_source_run(
                source_site=policy.name,
                run_at=_now(),
                status="error",
                details="no scraper adapter",
            )
            summary.results.append(
                SourceResult(name=policy.name, status="error", details="no scraper adapter")
            )
            continue

        now = _now()
        now_dt = dt.datetime.fromisoformat(now)

        # Disabled and cooling-down checks come before the interval and write no
        # source_runs row, so the failure streak and /status keep the real last attempt.
        if store.get_state(f"source_disabled:{policy.name}") == "1":
            logger.info("Skipping source=%s, disabled after repeated 403s", policy.name)
            summary.results.append(SourceResult(name=policy.name, status="skipped", details=DISABLED_DETAILS))
            continue
        until = _cooldown_until(store, policy.name, now_dt)
        if until is not None:
            logger.info("Skipping source=%s, cooling down until %s", policy.name, until.isoformat())
            summary.results.append(
                SourceResult(name=policy.name, status="skipped", details=_cooldown_details(until))
            )
            continue

        # Applies to manual runs too: the interval protects the site, not us.
        interval = effective_min_interval(policy.min_interval_seconds, now_dt)
        remaining = _wait_remaining(last_attempts.get(policy.name), interval, now)
        if remaining is not None:
            minutes = -(-int(remaining.total_seconds()) // 60)
            logger.info("Skipping source=%s, min interval not reached (%d min left)", policy.name, minutes)
            summary.results.append(
                SourceResult(name=policy.name, status="skipped", details=f"next run in {minutes} min")
            )
            continue

        streak = failure_streaks.get(policy.name, [])
        enabled_at = store.get_state(f"source_enabled_at:{policy.name}") or None
        # Failures before /source-enable were handled by whoever re-enabled the source;
        # announcements and the 45-minute error rule only look at what happened since.
        announce_streak = [row for row in streak if not enabled_at or row[0] > enabled_at]
        previous = announce_streak[-1][1] if announce_streak else None
        scraper = factory(settings, scope)
        try:
            logger.info("Running source=%s", policy.name)
            full_read_at = store.get_state(f"source_full_read_at:{policy.name}") or None
            stops_early = getattr(scraper, "stops_early", False)
            if stops_early:
                scraper.known_ids = frozenset(store.known_listing_ids(policy.name))
                scraper.full_read = _full_read_due(full_read_at, now_dt)
            # The 6-hourly full read of a paged source must see every page, so it sends no validators.
            conditional = policy.conditional and not (stops_early and scraper.full_read)
            if conditional:
                scraper.validators = _read_validators(store, policy.name)
            started = _now()
            listings = scraper.search(max_retries=policy.max_retries)
            logger.info("Source=%s returned %d listings", policy.name, len(listings))

            changed_count = 0
            for listing in listings:
                if store.upsert_listing(listing).changed:
                    changed_count += 1
            logger.info(
                "Source=%s listings=%d changed=%d", policy.name, len(listings), changed_count
            )

            if conditional:
                store.set_state(f"source_validators:{policy.name}", json.dumps(scraper.validators))

            details = f"listings={len(listings)},changed={changed_count}"
            partial = getattr(scraper, "partial", False)
            # A paged source's run is a full read only when the runner asked for one and the
            # scraper read it through; a normal run that reaches its page cap saw only part.
            full = (scraper.full_read and not partial) if stops_early else not partial
            if not full:
                # Listings on the pages we skipped were not seen; keep them dispatchable.
                # The ones read this run were upserted fresh, so their old rows stay untouched.
                store.touch_listings(
                    policy.name,
                    since=full_read_at or started,
                    now=_now(),
                    exclude_ids=[listing.source_listing_id for listing in listings],
                )
                details += ",partial=1"
            else:
                store.set_state(f"source_full_read_at:{policy.name}", started)
            store.write_source_run(
                source_site=policy.name,
                run_at=_now(),
                status="ok",
                details=details,
            )
            summary.results.append(
                SourceResult(
                    name=policy.name,
                    status="ok",
                    listings=len(listings),
                    changed=changed_count,
                    details=details,
                )
            )
            if _failure_was_announced(streak):
                notifier.notify_ops(f"[SOURCE_RECOVERED] {policy.name}")

        except NotModifiedError:
            logger.info("Source=%s not modified", policy.name)
            if full_read_at:
                # Nothing changed, so the listings of the last full read are still online.
                store.touch_listings(policy.name, since=full_read_at, now=_now(), exclude_ids=())
            details = "listings=0,changed=0,not_modified=1"
            store.write_source_run(
                source_site=policy.name,
                run_at=_now(),
                status="ok",
                details=details,
            )
            summary.results.append(SourceResult(name=policy.name, status="ok", details=details))
            if _failure_was_announced(streak):
                notifier.notify_ops(f"[SOURCE_RECOVERED] {policy.name}")

        except SourceBlockedError as error:
            logger.warning("Source blocked source=%s error=%s", policy.name, error)
            run_at = _now()
            run_dt = dt.datetime.fromisoformat(run_at)
            ops_message: str | None = None
            if error.status_code == 429:
                n = trailing_count(streak, 429, enabled_at) + 1
                until_dt = run_dt + dt.timedelta(seconds=cooldown_seconds(error.retry_after, n))
                store.set_state(f"source_cooldown_until:{policy.name}", until_dt.isoformat())
                details = f"blocked: status=429; cooldown_until={until_dt.isoformat()}"
                ops_message = f"[SOURCE_BLOCKED] {policy.name} - rate limited, {_cooldown_details(until_dt)}"
                announce = previous != "blocked"
            else:
                n = trailing_count(streak, 403, enabled_at) + 1
                if policy.auto_disable_on_block and n >= DISABLE_AFTER_403:
                    store.set_state(f"source_disabled:{policy.name}", "1")
                    details = "blocked: status=403; action=disabled"
                    ops_message = f"[SOURCE_DISABLED] {policy.name} after two 403s; re-enable with /source-enable"
                    announce = True
                else:
                    details = "blocked: status=403"
                    ops_message = f"[SOURCE_BLOCKED] {policy.name} - 403 forbidden"
                    announce = previous != "blocked"

            store.write_source_run(
                source_site=policy.name,
                run_at=run_at,
                status="blocked",
                details=details,
            )
            summary.results.append(SourceResult(name=policy.name, status="blocked", details=details))
            if announce:
                notifier.notify_ops(ops_message)

        except Exception as error:  # noqa: BLE001
            logger.exception("Source failed source=%s", policy.name)
            run_at = _now()
            store.write_source_run(
                source_site=policy.name,
                run_at=run_at,
                status="error",
                details=str(error),
            )
            summary.results.append(SourceResult(name=policy.name, status="error", details=str(error)))
            current = [*announce_streak, (run_at, "error", str(error))]
            if not _failure_was_announced(announce_streak) and _failure_was_announced(current):
                notifier.notify_ops(f"[SOURCE_ERROR] {policy.name} - {error}")

    return summary
