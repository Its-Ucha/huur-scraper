from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Callable

from src.apply.models import Applicant, SiteAccount
from src.config import Settings
from src.models.listing import Listing


class NeedsUserError(Exception):
    """The user must do something first. The message is shown to them, with no personal data."""


class ApplyFailedError(Exception):
    """Nothing was sent. The message is shown to the user, with no personal data."""


@dataclass(frozen=True)
class AdapterOutcome:
    detail: str
    preview: str | None = None


@dataclass
class ApplyContext:
    listing: Listing
    applicant: Applicant
    account: SiteAccount | None
    options: dict[str, str]
    settings: Settings
    dry_run: bool
    on_submitting: Callable[[], None]
    submitting: bool = False

    def checkpoint_submitting(self) -> None:
        self.on_submitting()
        self.submitting = True


class ApplyAdapter(ABC):
    """One per site. In dry-run, return a preview without calling checkpoint_submitting().
    Otherwise call it immediately before the single irreversible request."""

    name: str
    account_site: str | None
    required_fields: frozenset[str]

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    @abstractmethod
    def apply(self, ctx: ApplyContext) -> AdapterOutcome:
        ...
