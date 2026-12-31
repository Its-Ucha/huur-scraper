from __future__ import annotations

import logging

from src.apply.base import ApplyAdapter
from src.apply.config import ApplyConfig, load_apply_configs
from src.apply.crypto import InvalidKeyError, SecretBox
from src.apply.factories import APPLY_FACTORIES
from src.apply.models import FAILED, SUBMITTED
from src.config import Settings
from src.scrapers.factories import REGISTRY_FILE
from src.storage.sqlite_store import SQLiteStore

LOGGER = logging.getLogger(__name__)

FAILURE_DISABLE_THRESHOLD = 3


def _streak_key(source: str) -> str:
    return f"apply_failstreak:{source}"


def _disabled_key(source: str) -> str:
    return f"apply_disabled:{source}"


class ApplyService:
    """Decides who may apply where. Only __init__, record_outcome, enable and status_rows
    touch the database; everything else is safe to call on the event loop."""

    def __init__(
        self,
        settings: Settings,
        store: SQLiteStore,
        configs: dict[str, ApplyConfig],
        factories: dict[str, type[ApplyAdapter]],
        box: SecretBox | None,
    ) -> None:
        self.settings = settings
        self.store = store
        self.configs = configs
        self.factories = factories
        self.box = box
        # Set when applying had to stop at runtime (e.g. the startup reconcile failed).
        self._unavailable_reason: str | None = None
        self._auto_disabled = {
            source for source in configs if store.get_state(_disabled_key(source)) == "1"
        }

    @classmethod
    def from_settings(cls, settings: Settings, store: SQLiteStore) -> "ApplyService":
        box = None
        try:
            box = SecretBox.from_key(settings.apply_secret_key)
        except InvalidKeyError:
            if settings.apply_enabled:
                LOGGER.warning("APPLY_SECRET_KEY is missing or invalid; applying is off")
        try:
            configs = load_apply_configs(REGISTRY_FILE)
        except Exception as error:  # noqa: BLE001 - a bad apply block must never stop the bot
            # Only the error type: YAML parser messages quote the file's contents.
            LOGGER.warning(
                "Could not read the apply blocks in sources.yaml (%s); applying is off for every source",
                type(error).__name__,
            )
            configs = {}
        return cls(settings, store, configs, APPLY_FACTORIES, box)

    @property
    def enabled(self) -> bool:
        return (
            self.settings.apply_enabled
            and self.box is not None
            and self._unavailable_reason is None
        )

    def disabled_reason(self) -> str | None:
        if not self.settings.apply_enabled:
            return "Applying is switched off (APPLY_ENABLED)."
        if self.box is None:
            return "APPLY_SECRET_KEY is missing or invalid."
        return self._unavailable_reason

    def mark_unavailable(self, reason: str) -> None:
        """Switches applying off until restart; `reason` is shown by /status and the apply commands."""
        self._unavailable_reason = reason

    def user_allowed(self, user_id: int) -> bool:
        return user_id in self.settings.apply_user_ids

    def adapter_class(self, source: str) -> type[ApplyAdapter] | None:
        config = self.configs.get(source)
        return self.factories.get(config.adapter) if config is not None else None

    def available(self, source: str, owner_user_id: int) -> bool:
        config = self.configs.get(source)
        return (
            self.enabled
            and self.user_allowed(owner_user_id)
            and config is not None
            and config.enabled
            and self.adapter_class(source) is not None
            and source not in self._auto_disabled
        )

    def build_adapter(self, source: str) -> ApplyAdapter:
        return self.adapter_class(source)(self.settings)

    def options(self, source: str) -> dict[str, str]:
        config = self.configs.get(source)
        return dict(config.options) if config is not None else {}

    def configured_sources(self) -> list[str]:
        return [source for source in self.configs if self.adapter_class(source) is not None]

    def _failstreak(self, source: str) -> int:
        try:
            return int(self.store.get_state(_streak_key(source), "0"))
        except (TypeError, ValueError):
            return 0

    def record_outcome(self, source: str, state: str) -> bool:
        if state == SUBMITTED:
            self.store.set_state(_streak_key(source), "0")
            return False
        if state != FAILED:
            return False
        streak = self._failstreak(source) + 1
        self.store.set_state(_streak_key(source), str(streak))
        if streak >= FAILURE_DISABLE_THRESHOLD and source not in self._auto_disabled:
            self.store.set_state(_disabled_key(source), "1")
            self._auto_disabled.add(source)
            return True
        return False

    def enable(self, source: str) -> None:
        self.store.set_state(_streak_key(source), "0")
        self.store.set_state(_disabled_key(source), "0")
        self._auto_disabled.discard(source)

    def status_rows(self) -> list[tuple[str, str, bool, bool, int]]:
        return [
            (source, config.adapter, config.enabled, source in self._auto_disabled,
             self._failstreak(source))
            for source, config in self.configs.items()
            if self.adapter_class(source) is not None
        ]
