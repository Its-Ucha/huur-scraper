from __future__ import annotations

import datetime as dt
from email.utils import parsedate_to_datetime

MIN_COOLDOWN = 900
MAX_COOLDOWN = 86400
DEFAULT_COOLDOWN = 3600
DISABLE_AFTER_403 = 2


def parse_retry_after(value: str | None, now: dt.datetime) -> int | None:
    """Seconds to wait from `now` for a Retry-After header, or None if unusable.

    Accepts integer seconds or an HTTP date. `now` must be timezone-aware UTC.
    A missing value, garbage, zero, a negative number or a past date gives None.
    A date without a timezone is read as UTC.
    """
    if value is None:
        return None
    text = value.strip()
    if not text:
        return None
    if text.isascii() and text.isdigit():
        try:
            seconds = int(text)
        except ValueError:
            return None
        return seconds if seconds > 0 else None
    try:
        when = parsedate_to_datetime(text)
    except (TypeError, ValueError, OverflowError, IndexError):
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=dt.timezone.utc)
    seconds = int((when - now).total_seconds())
    return seconds if seconds > 0 else None


def cooldown_seconds(retry_after: int | None, consecutive_429: int) -> int:
    """Cool-down after a 429, clamped to [MIN_COOLDOWN, MAX_COOLDOWN].

    A Retry-After value wins over doubling; otherwise DEFAULT_COOLDOWN doubles
    with each consecutive 429 run (n < 1 counts as 1).
    """
    if retry_after is not None:
        seconds = retry_after
    else:
        n = max(consecutive_429, 1)
        seconds = DEFAULT_COOLDOWN * 2 ** min(n - 1, 20)
    return max(MIN_COOLDOWN, min(MAX_COOLDOWN, seconds))


def block_status(details: str | None) -> int | None:
    """Return 403 or 429 when `details` is a blocked-run detail string, else None."""
    if not details:
        return None
    for code in (403, 429):
        if details.startswith(f"blocked: status={code}"):
            return code
    return None


def trailing_count(streak: list[tuple[str, str, str]], code: int, since: str | None) -> int:
    """Count rows at the end of `streak` (run_at, status, details) with block_status == code.

    Stops at the first non-matching row. When `since` is given, only rows with
    run_at > since count. run_at values are ISO strings from the same writer,
    so comparing them lexically is valid.
    """
    count = 0
    for run_at, _status, details in reversed(streak):
        if since is not None and not run_at > since:
            break
        if block_status(details) != code:
            break
        count += 1
    return count
