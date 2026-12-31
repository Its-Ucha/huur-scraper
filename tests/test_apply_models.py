import tempfile
import unittest
from pathlib import Path

from src.apply.config import ApplyConfig, load_apply_configs
from src.apply.models import (
    ALLOWED_TRANSITIONS,
    SUBMISSION_UNKNOWN,
    SUBMITTED,
    SUBMITTING,
    Applicant,
)
from src.scrapers.registry import load_source_policies


class ApplicantTests(unittest.TestCase):
    def test_missing_lists_empty_and_none_in_field_order(self) -> None:
        a = Applicant(full_name="Zoë", email="", phone=None, motivation="Hoi")
        self.assertEqual(a.missing({"phone", "email", "full_name", "motivation"}), ["email", "phone"])

    def test_dict_round_trip_ignores_unknown(self) -> None:
        a = Applicant(full_name="Zoë", household_size=2, gross_monthly_income=4200)
        self.assertEqual(Applicant.from_dict({**a.to_dict(), "legacy": "x"}), a)


class TransitionTableTests(unittest.TestCase):
    def test_submitting_can_only_end_submitted_or_unknown(self) -> None:
        self.assertEqual(ALLOWED_TRANSITIONS[SUBMITTING], {SUBMITTED, SUBMISSION_UNKNOWN})
        self.assertEqual(ALLOWED_TRANSITIONS[SUBMITTED], frozenset())


class ApplyConfigTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def test_reads_apply_blocks_only(self) -> None:
        path = Path(self.tmp.name) / "sources.yaml"
        path.write_text(
            "sources:\n"
            "  - {name: a, mode: SCRAPE, min_interval_seconds: 1, max_retries: 0, auto_disable_on_block: true,\n"
            "     apply: {adapter: email, to: x@example.com, subject: 'Re {address}'}}\n"
            "  - {name: b, mode: SCRAPE, min_interval_seconds: 1, max_retries: 0, auto_disable_on_block: true}\n",
            encoding="utf-8",
        )
        configs = load_apply_configs(path)
        self.assertEqual(list(configs), ["a"])
        self.assertEqual(configs["a"], ApplyConfig("a", "email", True, {"to": "x@example.com", "subject": "Re {address}"}))
        self.assertEqual([p.name for p in load_source_policies(path)], ["a", "b"])

    def test_enabled_false_is_honoured(self) -> None:
        path = Path(self.tmp.name) / "sources.yaml"
        path.write_text(
            "sources:\n  - {name: a, apply: {adapter: email, enabled: false}}\n",
            encoding="utf-8",
        )
        self.assertFalse(load_apply_configs(path)["a"].enabled)




class RealSourcesApplyConfigTests(unittest.TestCase):
    def test_thehaguerealestate_applies_by_email(self) -> None:
        from src.scrapers.factories import REGISTRY_FILE

        config = load_apply_configs(REGISTRY_FILE)["thehaguerealestate"]
        self.assertEqual(config.adapter, "email")
        self.assertTrue(config.enabled)
        self.assertEqual(config.options["to"], "info@thres.nl")
        self.assertIn("{address}", config.options["subject"])

    def test_every_apply_block_names_a_known_adapter(self) -> None:
        from src.apply.factories import APPLY_FACTORIES
        from src.scrapers.factories import REGISTRY_FILE

        for source, config in load_apply_configs(REGISTRY_FILE).items():
            self.assertIn(config.adapter, APPLY_FACTORIES, source)


if __name__ == "__main__":
    unittest.main()
