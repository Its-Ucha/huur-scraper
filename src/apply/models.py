from __future__ import annotations

from dataclasses import dataclass, field, fields
from typing import Iterable

QUEUED = "queued"
SUBMITTING = "submitting"
SUBMITTED = "submitted"
AWAITING_USER = "awaiting_user"
FAILED = "failed"
SUBMISSION_UNKNOWN = "submission_unknown"
CANCELLED = "cancelled"

ALLOWED_TRANSITIONS: dict[str, frozenset[str]] = {
    QUEUED: frozenset({SUBMITTING, FAILED, AWAITING_USER, CANCELLED}),
    SUBMITTING: frozenset({SUBMITTED, SUBMISSION_UNKNOWN}),
    FAILED: frozenset({QUEUED, CANCELLED}),
    AWAITING_USER: frozenset({QUEUED, CANCELLED}),
    # No CANCELLED: a cancelled row reopens on a new Apply tap, which could send twice.
    SUBMISSION_UNKNOWN: frozenset({SUBMITTED, QUEUED}),
    SUBMITTED: frozenset(),
    CANCELLED: frozenset({QUEUED}),
}

# A new Apply tap re-queues these; any other existing state blocks it.
REOPENABLE = frozenset({FAILED, CANCELLED})

APPLICANT_FIELDS: tuple[str, ...] = (
    "full_name",
    "email",
    "phone",
    "date_of_birth",
    "current_city",
    "household_size",
    "employment_type",
    "employer",
    "gross_monthly_income",
    "motivation",
    "signature",
)


@dataclass(frozen=True)
class Applicant:
    full_name: str | None = None
    email: str | None = None
    phone: str | None = None
    date_of_birth: str | None = None
    current_city: str | None = None
    household_size: int | None = None
    employment_type: str | None = None
    employer: str | None = None
    gross_monthly_income: int | None = None
    motivation: str | None = None
    signature: str | None = None

    def __repr__(self) -> str:
        # Only which fields are set: personal data must never reach a log or traceback.
        filled = [name for name in APPLICANT_FIELDS if getattr(self, name) not in (None, "")]
        return f"Applicant(set={filled})"

    def to_dict(self) -> dict:
        return {name: getattr(self, name) for name in APPLICANT_FIELDS}

    @classmethod
    def from_dict(cls, data: dict) -> "Applicant":
        known = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in data.items() if k in known})

    def missing(self, required: Iterable[str]) -> list[str]:
        wanted = set(required)
        return [
            name
            for name in APPLICANT_FIELDS
            if name in wanted and getattr(self, name) in (None, "")
        ]


SMTP_SITE = "smtp"
GMAIL_HOST = "smtp.gmail.com"
GMAIL_PORT = 587


@dataclass(frozen=True)
class SiteAccount:
    site: str
    username: str = field(repr=False)
    password: str = field(repr=False)
    host: str | None = None
    port: int | None = None
    session: dict | None = field(default=None, repr=False)


@dataclass(frozen=True)
class Application:
    id: int
    profile_id: int
    listing_ref: str
    dedupe_key: str
    adapter: str
    state: str
    detail: str
    alert_message_id: int | None
    created_at: str
    updated_at: str
    submitted_at: str | None


@dataclass(frozen=True)
class ApplyResult:
    state: str
    detail: str
    preview: str | None = None
    # True when this outcome just switched the source's adapter off.
    auto_disabled: bool = False
