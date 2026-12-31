from __future__ import annotations

from src.apply.base import (
    AdapterOutcome,
    ApplyAdapter,
    ApplyContext,
    ApplyFailedError,
    NeedsUserError,
)
from src.config import Settings


class FakeAdapter(ApplyAdapter):
    name = "fake"
    account_site = None
    required_fields = frozenset({"full_name"})

    def __init__(self, settings: Settings, behaviour: str = "ok", account_site: str | None = None):
        super().__init__(settings)
        self.behaviour = behaviour
        self.account_site = account_site
        self.calls = 0

    def apply(self, ctx: ApplyContext) -> AdapterOutcome:
        self.calls += 1
        if self.behaviour == "needs_user":
            raise NeedsUserError("Log in again")
        if self.behaviour == "fail_before":
            raise ApplyFailedError("Form rejected")
        if self.behaviour == "no_checkpoint":
            return AdapterOutcome("done")
        if ctx.dry_run:
            return AdapterOutcome("preview", preview="PREVIEW")
        ctx.checkpoint_submitting()
        if self.behaviour == "fail_after":
            raise RuntimeError("boom")
        return AdapterOutcome("Sent")


class FakeService:
    def __init__(self, adapter: ApplyAdapter, available: bool = True, auto_disable: bool = False,
                 options: dict | None = None):
        self.adapter = adapter
        self._options = options or {}
        self.is_available = available
        self.auto_disable = auto_disable
        self.outcomes: list[tuple[str, str]] = []

    def available(self, source: str, owner_user_id: int) -> bool:
        return self.is_available

    def build_adapter(self, source: str) -> ApplyAdapter:
        return self.adapter

    def options(self, source: str) -> dict:
        return dict(self._options)

    def record_outcome(self, source: str, state: str) -> bool:
        self.outcomes.append((source, state))
        return self.auto_disable
