from __future__ import annotations

import datetime as dt
import unittest

from src.bot.apply_checks import (
    mask,
    normalize_app_password,
    parse_birth_date,
    parse_household,
    parse_income,
    validate_email,
)


class ApplyChecksTests(unittest.TestCase):
    def test_parse_income_formats(self) -> None:
        for text in ("4200", "€ 4.200", "4,200", "4.200,50", "4200.50"):
            self.assertEqual(parse_income(text), 4200)
        for bad in ("", "abc", "0", "200000"):
            with self.assertRaises(ValueError):
                parse_income(bad)

    def test_parse_household(self) -> None:
        self.assertEqual(parse_household(" 2 "), 2)
        for bad in ("0", "13", "x", ""):
            with self.assertRaises(ValueError):
                parse_household(bad)

    def test_app_password_spaces_removed(self) -> None:
        self.assertEqual(normalize_app_password(" abcd efgh ijkl mnop "), "abcdefghijklmnop")
        with self.assertRaises(ValueError):
            normalize_app_password("short")

    def test_birth_date_formats(self) -> None:
        self.assertEqual(parse_birth_date("03-02-1995"), "1995-02-03")
        self.assertEqual(parse_birth_date("03/02/1995"), "1995-02-03")
        self.assertEqual(parse_birth_date("1995-02-03"), "1995-02-03")

    def test_birth_date_rejects_bad_values(self) -> None:
        too_young = (dt.date.today() - dt.timedelta(days=365 * 10)).isoformat()
        for bad in ("31-02-1995", "nonsense", "1800-01-01", too_young):
            with self.assertRaises(ValueError):
                parse_birth_date(bad)

    def test_validate_email(self) -> None:
        self.assertEqual(validate_email(" a@b.nl "), "a@b.nl")
        for bad in ("a", "a@b", "a@@b.nl", "a@b@c.nl"):
            with self.assertRaises(ValueError):
                validate_email(bad)

    def test_mask(self) -> None:
        self.assertEqual(mask("Jan"), "J•••")
        self.assertEqual(mask(None), "—")
        self.assertEqual(mask(""), "—")


if __name__ == "__main__":
    unittest.main()
