from __future__ import annotations

import unittest

from src.filtering.twins import address_parts, same_home, street_and_number
from tests.helpers import make_listing


def vn(**overrides):
    values = dict(
        source_site="vastgoednederland",
        title="Dedemsvaartweg 787",
        city="'s-Gravenhage",
        rent_price=2000,
        living_area_m2=95,
    )
    values.update(overrides)
    return make_listing(**values)


def rotsvast(**overrides):
    values = dict(
        source_site="rotsvast",
        title="Dedemsvaartweg",
        city="Den Haag",
        rent_price=2050,
        living_area_m2=96,
    )
    values.update(overrides)
    return make_listing(**values)


class StreetAndNumberTests(unittest.TestCase):
    def test_titles(self) -> None:
        self.assertEqual(street_and_number("Zwolsestraat 352"), ("zwolsestraat", "352"))
        self.assertEqual(street_and_number("Prinses Beatrixlaan 9 81"), ("prinsesbeatrixlaan", "9"))
        self.assertEqual(street_and_number("Jacob Gillesstraat 2582XW Den Haag"), ("jacobgillesstraat", None))
        self.assertEqual(street_and_number("Churchilllaan"), ("churchilllaan", None))
        self.assertEqual(street_and_number("Van Kinsbergenstraat 128"), ("vankinsbergenstraat", "128"))


class AddressPartsTests(unittest.TestCase):
    def test_additions(self) -> None:
        self.assertEqual(address_parts("Trompstraat 166IA"), ("trompstraat", "166", "ia"))
        self.assertEqual(address_parts("Prinses Beatrixlaan 9 81"), ("prinsesbeatrixlaan", "9", "81"))
        self.assertEqual(address_parts("Frederik Hendriklaan 228A"), ("frederikhendriklaan", "228", "a"))
        self.assertEqual(address_parts("Laan 12-3"), ("laan", "12", "3"))
        self.assertEqual(address_parts("Laan 104 H"), ("laan", "104", "h"))
        self.assertEqual(address_parts("Laan 12hs"), ("laan", "12", "hs"))
        self.assertEqual(address_parts("Zwolsestraat 352"), ("zwolsestraat", "352", None))

    def test_city_words_and_accents(self) -> None:
        self.assertEqual(address_parts("Zwolsestraat Den Haag", "'s-Gravenhage"), ("zwolsestraat", None, None))
        self.assertEqual(address_parts("Zwolsestraat 352, Delft", "Delft"), ("zwolsestraat", "352", None))
        self.assertEqual(address_parts("Oost-Indi\u00eb 5"), address_parts("Oost-Indie 5"))


class SameHomeTests(unittest.TestCase):
    def test_twin_across_sources(self) -> None:
        self.assertTrue(same_home(vn(), rotsvast()))
        self.assertTrue(same_home(rotsvast(), vn()))

    def test_same_source_is_never_a_twin(self) -> None:
        self.assertFalse(same_home(vn(), vn(rent_price=2010)))

    def test_different_house_numbers(self) -> None:
        self.assertFalse(same_home(vn(title="Zwolsestraat 352"), rotsvast(title="Zwolsestraat 354")))

    def test_additions_keep_units_apart(self) -> None:
        def pair(a, b):
            return same_home(vn(title=a, city="Delft"), rotsvast(title=b, city="Delft"))

        self.assertFalse(pair("Prinses Beatrixlaan 9 81", "Prinses Beatrixlaan 9 94"))
        self.assertFalse(pair("Frederik Hendriklaan 228A", "Frederik Hendriklaan 228D"))
        self.assertTrue(pair("Frederik Hendriklaan 228D", "Frederik Hendriklaan 228"))
        self.assertTrue(pair("Dedemsvaartweg", "Dedemsvaartweg 787"))

    def test_no_numbers_but_different_rent_or_area(self) -> None:
        self.assertFalse(same_home(vn(title="Churchilllaan"), rotsvast(title="Churchilllaan", rent_price=2500)))
        self.assertFalse(same_home(vn(title="Churchilllaan"), rotsvast(title="Churchilllaan", living_area_m2=120)))

    def test_rent_and_area_tolerance(self) -> None:
        self.assertFalse(same_home(vn(), rotsvast(rent_price=2200)))
        self.assertFalse(same_home(vn(), rotsvast(living_area_m2=105)))

    def test_missing_rent_or_area(self) -> None:
        self.assertFalse(same_home(vn(rent_price=None), rotsvast()))
        self.assertFalse(same_home(vn(), rotsvast(rent_price=None)))
        self.assertFalse(same_home(vn(living_area_m2=None), rotsvast()))
        self.assertFalse(same_home(vn(), rotsvast(living_area_m2=None)))

    def test_unresolved_or_different_municipality(self) -> None:
        self.assertFalse(same_home(vn(city="Nergens"), rotsvast(city="Nergens")))
        self.assertFalse(same_home(vn(), rotsvast(city="Nergens")))
        self.assertFalse(same_home(vn(), rotsvast(city="Delft")))


if __name__ == "__main__":
    unittest.main()
