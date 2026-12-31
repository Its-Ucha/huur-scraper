from __future__ import annotations

import datetime as dt
from zoneinfo import ZoneInfo

QUIET_TZ = ZoneInfo("Europe/Amsterdam")
QUIET_START = 0
QUIET_END = 6
QUIET_MIN_INTERVAL = 7200


def is_quiet(now_utc: dt.datetime) -> bool:
    """True when local time in QUIET_TZ is in [QUIET_START, QUIET_END) hours."""
    if now_utc.tzinfo is None:
        raise ValueError("now_utc must be timezone-aware")
    hour = now_utc.astimezone(QUIET_TZ).hour
    return QUIET_START <= hour < QUIET_END


def effective_min_interval(min_interval_seconds: int, now_utc: dt.datetime) -> int:
    if is_quiet(now_utc):
        return max(min_interval_seconds, QUIET_MIN_INTERVAL)
    return min_interval_seconds
