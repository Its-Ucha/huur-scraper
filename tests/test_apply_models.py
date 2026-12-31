import tempfile
import unittest
from pathlib import Path

from src.apply.config import ApplyConfig, load_apply_configs
from src.apply.models import (
    ALLOWED_TRANSITIONS,
    CANCELLED,
    SUBMISSION_UNKNOWN,
    SUBMITTED,
    SUBMITTING,
    Applicant,
    SiteAccount,
)
from src.scrapers.registry import load_source_policies


class ApplicantTests(unittest.TestCase):
    def test_missing_lists_empty_and_none_in_field_order(self) -> None:
        a = Applicant(full_name="Zoë", email="", phone=None, motivation="Hoi")
        self.assertEqual(a.missing({"phone", "email", "full_name", "motivation"}), ["email", "phone"])

    def test_dict_round_trip_ignores_unknown(self) -> None:
        a = Applicant(full_name="Zoë", household_size=2, gross_monthly_income=4200)
        self.assertEqual(Applicant.from_dict({**a.to_dict(), "legacy": "x"}), a)


class SecretReprTests(unittest.TestCase):
    def test_applicant_repr_hides_values(self) -> None:
        a = Applicant(full_name="Zoë Secret", email="zoe@secret.nl", phone="0611112222",
                      gross_monthly_income=4321, motivation="private words")
        text = repr(a)
        for value in ("Zoë Secret", "zoe@secret.nl", "0611112222", "4321", "private words"):
            self.assertNotIn(value, text)
        self.assertIn("full_name", text)
        self.assertNotIn("signature", text)

    def test_site_account_repr_hides_credentials(self) -> None:
        account = SiteAccount("smtp", "me@secret.nl", "hunter2hunter2xx", "smtp.gmail.com", 587,
                              {"cookie": "sessiontoken123"})
        text = repr(account)
        for value in ("me@secret.nl", "hunter2hunter2xx", "sessiontoken123"):
            self.assertNotIn(value, text)
        self.assertIn("smtp.gmail.com", text)

    def test_settings_repr_hides_secrets(self) -> None:
        from tests.helpers import make_settings

        settings = make_settings(apply_secret_key="fernet-key-secret", discord_bot_token="bot-token-secret")
        text = repr(settings)
        self.assertNotIn("fernet-key-secret", text)
        self.assertNotIn("bot-token-secret", text)


class TransitionTableTests(unittest.TestCase):
    def test_submitting_can_only_end_submitted_or_unknown(self) -> None:
        self.assertEqual(ALLOWED_TRANSITIONS[SUBMITTING], {SUBMITTED, SUBMISSION_UNKNOWN})
        self.assertEqual(ALLOWED_TRANSITIONS[SUBMITTED], frozenset())

    def test_unclear_send_cannot_be_cancelled(self) -> None:
        # A cancelled row reopens on a new Apply tap, which would send a second time.
        self.assertNotIn(CANCELLED, ALLOWED_TRANSITIONS[SUBMISSION_UNKNOWN])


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

    def write(self, text: str) -> Path:
        path = Path(self.tmp.name) / "sources.yaml"
        path.write_text(text, encoding="utf-8")
        return path

    def test_malformed_blocks_are_skipped_and_good_ones_load(self) -> None:
        path = self.write(
            "sources:\n"
            "  - {name: no_adapter, apply: {enabled: true, to: secret@example.com}}\n"
            "  - {name: plain_string, apply: email}\n"
            "  - {name: number_adapter, apply: {adapter: 5}}\n"
            "  - {name: good, apply: {adapter: email, to: x@example.com}}\n"
            "  - just-a-string\n"
            "  - {apply: {adapter: email}}\n"
        )
        with self.assertLogs("src.apply.config", level="WARNING") as logs:
            configs = load_apply_configs(path)
        self.assertEqual(list(configs), ["good"])
        self.assertEqual(configs["good"].options, {"to": "x@example.com"})
        output = "\n".join(logs.output)
        for source in ("no_adapter", "plain_string", "number_adapter"):
            self.assertIn(source, output)
        self.assertNotIn("secret@example.com", output)

    def test_null_or_odd_sources_give_no_configs(self) -> None:
        for text in ("sources:\n", "sources: email\n", "- a\n- b\n", ""):
            with self.subTest(text=text):
                self.assertEqual(load_apply_configs(self.write(text)), {})

    def test_enabled_accepts_bools_and_true_false_strings(self) -> None:
        path = self.write(
            "sources:\n"
            "  - {name: a, apply: {adapter: email, enabled: 'false'}}\n"
            "  - {name: b, apply: {adapter: email, enabled: 'FALSE'}}\n"
            "  - {name: c, apply: {adapter: email, enabled: 'True'}}\n"
            "  - {name: d, apply: {adapter: email, enabled: true}}\n"
            "  - {name: e, apply: {adapter: email, enabled: false}}\n"
            "  - {name: f, apply: {adapter: email}}\n"
        )
        configs = load_apply_configs(path)
        self.assertEqual(
            {name: config.enabled for name, config in configs.items()},
            {"a": False, "b": False, "c": True, "d": True, "e": False, "f": True},
        )

    def test_unclear_enabled_value_disables_with_warning(self) -> None:
        path = self.write(
            "sources:\n"
            "  - {name: a, apply: {adapter: email, enabled: 'off-ish'}}\n"
            "  - {name: b, apply: {adapter: email, enabled: 1}}\n"
            "  - {name: c, apply: {adapter: email, enabled: }}\n"
        )
        with self.assertLogs("src.apply.config", level="WARNING") as logs:
            configs = load_apply_configs(path)
        self.assertEqual({name: config.enabled for name, config in configs.items()},
                         {"a": False, "b": False, "c": False})
        output = "\n".join(logs.output)
        for source in ("a", "b", "c"):
            self.assertIn(f"source {source}", output)
        self.assertNotIn("off-ish", output)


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
