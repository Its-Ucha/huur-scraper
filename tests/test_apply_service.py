from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src.apply.base import AdapterOutcome, ApplyAdapter
from src.apply.config import ApplyConfig
from src.apply.crypto import SecretBox
from src.apply.models import AWAITING_USER, FAILED, SUBMITTED
from src.apply.service import ApplyService
from src.storage.sqlite_store import SQLiteStore
from tests.helpers import make_settings

SOURCE = "thehaguerealestate"


class TinyAdapter(ApplyAdapter):
    name = "tiny"
    account_site = None
    required_fields = frozenset()

    def apply(self, ctx):
        return AdapterOutcome("ok")


class ApplyServiceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.db_path = Path(self.tmp.name) / "test.db"
        self.store = SQLiteStore(self.db_path)
        self.box = SecretBox.from_key(SecretBox.generate_key())

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def service(self, enabled=True, users=(42,), config_enabled=True, box="default") -> ApplyService:
        settings = make_settings(apply_enabled=enabled, apply_user_ids=list(users))
        configs = {
            SOURCE: ApplyConfig(SOURCE, "tiny", config_enabled, {"to": "a@b.nl"}),
            "orphan": ApplyConfig("orphan", "missing", True, {}),
        }
        return ApplyService(
            settings, self.store, configs, {"tiny": TinyAdapter},
            self.box if box == "default" else box,
        )

    def test_available_requires_every_condition(self):
        svc = self.service(enabled=True, users=[42], config_enabled=True)
        self.assertTrue(svc.available(SOURCE, 42))
        self.assertFalse(svc.available(SOURCE, 7))
        self.assertFalse(self.service(enabled=False, users=[42]).available(SOURCE, 42))
        self.assertFalse(self.service(enabled=True, users=[42], config_enabled=False).available(SOURCE, 42))
        self.assertFalse(self.service(box=None).available(SOURCE, 42))
        self.assertFalse(svc.available("vesteda", 42))
        self.assertFalse(svc.available("orphan", 42))

    def test_three_failures_disable_and_success_resets(self):
        svc = self.service()
        self.assertFalse(svc.record_outcome(SOURCE, FAILED))
        svc.record_outcome(SOURCE, SUBMITTED)
        self.assertEqual([svc.record_outcome(SOURCE, FAILED) for _ in range(3)], [False, False, True])
        self.assertFalse(svc.available(SOURCE, 42))
        self.assertFalse(svc.record_outcome(SOURCE, FAILED))
        svc.enable(SOURCE)
        self.assertTrue(svc.available(SOURCE, 42))

    def test_awaiting_user_does_not_count(self):
        svc = self.service()
        for _ in range(5):
            svc.record_outcome(SOURCE, AWAITING_USER)
        self.assertTrue(svc.available(SOURCE, 42))

    def test_disabled_state_survives_restart(self):
        svc = self.service()
        for _ in range(3):
            svc.record_outcome(SOURCE, FAILED)
        self.assertFalse(self.service().available(SOURCE, 42))
        self.assertEqual(self.service().status_rows()[0], (SOURCE, "tiny", True, True, 3))

    def test_status_rows_and_configured_sources(self):
        svc = self.service()
        svc.record_outcome(SOURCE, FAILED)
        self.assertEqual(svc.status_rows(), [(SOURCE, "tiny", True, False, 1)])
        self.assertEqual(svc.configured_sources(), [SOURCE])

    def test_build_adapter_options_and_class(self):
        svc = self.service()
        self.assertIsInstance(svc.build_adapter(SOURCE), TinyAdapter)
        self.assertEqual(svc.options(SOURCE), {"to": "a@b.nl"})
        self.assertIs(svc.adapter_class(SOURCE), TinyAdapter)
        self.assertIsNone(svc.adapter_class("vesteda"))

    def test_disabled_reason_precedence(self):
        self.assertIsNone(self.service().disabled_reason())
        self.assertEqual(
            self.service(enabled=False, box=None).disabled_reason(),
            "Applying is switched off (APPLY_ENABLED).",
        )
        self.assertEqual(
            self.service(box=None).disabled_reason(), "APPLY_SECRET_KEY is missing or invalid."
        )

    def test_invalid_key_disables_with_reason(self):
        with self.assertLogs("src.apply.service", level="WARNING") as logs:
            svc = ApplyService.from_settings(
                make_settings(apply_enabled=True, apply_secret_key="bad"), self.store
            )
        self.assertIn("APPLY_SECRET_KEY is missing or invalid; applying is off", logs.output[0])
        self.assertFalse(svc.enabled)
        self.assertEqual(svc.disabled_reason(), "APPLY_SECRET_KEY is missing or invalid.")

    def test_unreadable_apply_yaml_still_builds_service(self):
        path = Path(self.tmp.name) / "sources.yaml"
        for text in ("sources: [\n  - {name: a, apply: {to: secret@example.com\n",
                     "sources:\n  - {name: a, apply: {enabled: true}}\n",
                     "sources:\n  - {name: a, apply: email}\n",
                     "sources:\n"):
            with self.subTest(text=text):
                path.write_text(text, encoding="utf-8")
                with patch("src.apply.service.REGISTRY_FILE", path):
                    svc = ApplyService.from_settings(make_settings(apply_enabled=False), self.store)
                self.assertEqual(svc.configs, {})
                self.assertFalse(svc.enabled)

    def test_unreadable_apply_yaml_logs_without_contents(self):
        path = Path(self.tmp.name) / "sources.yaml"
        path.write_text("sources: [\n  - {name: a, apply: {to: secret@example.com\n", encoding="utf-8")
        with patch("src.apply.service.REGISTRY_FILE", path), \
                self.assertLogs("src.apply.service", level="WARNING") as logs:
            svc = ApplyService.from_settings(make_settings(apply_enabled=False), self.store)
        self.assertEqual(svc.configs, {})
        self.assertNotIn("secret@example.com", "\n".join(logs.output))

    def test_mark_unavailable_switches_applying_off(self):
        svc = self.service()
        self.assertTrue(svc.available(SOURCE, 42))
        svc.mark_unavailable("Applying hit an error at startup.")
        self.assertFalse(svc.enabled)
        self.assertFalse(svc.available(SOURCE, 42))
        self.assertEqual(svc.disabled_reason(), "Applying hit an error at startup.")

    def test_valid_key_builds_box_even_when_off(self):
        key = SecretBox.generate_key()
        svc = ApplyService.from_settings(make_settings(apply_secret_key=key), self.store)
        self.assertIsNotNone(svc.box)
        self.assertFalse(svc.enabled)


if __name__ == "__main__":
    unittest.main()
