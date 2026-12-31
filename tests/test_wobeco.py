from __future__ import annotations

import unittest
from unittest.mock import Mock, patch
from urllib.parse import unquote

from src.config import Settings
from src.scrapers.sites.wobeco import WobecoScraper

APARTMENT = {
    "data": {
        "id": 42,
        "page_item_url": "some-street-1",
        "street-zip-city": "Some Street 1, 2611 AB Delft",
        "city": " Delft ",
        "forrent": "Te huur",
        "price": 1100,
        "surface": "55",
        "num_bedrooms": 2,
        "counts": {"total_rooms": 3},
        "property_type_1": "Appartement",
        "interior": "Gestoffeerd",
        "locality": {"zipcode": "2611 AB", "street": "Some Street", "number": 1, "addition": "A"},
    }
}


def page(n_items: int, total_pages: int) -> dict:
    return {
        "values": [{"data": {"id": i, "property_type_1": "Appartement"}} for i in range(n_items)],
        "page": {"totalPages": total_pages},
    }


class WobecoScraperTests(unittest.TestCase):
    def setUp(self) -> None:
        self.scraper = WobecoScraper(Mock(spec=Settings))

    def test_parse_item_fields(self) -> None:
        listing = self.scraper.parse_item(APARTMENT)
        self.assertEqual(listing.source_listing_id, "42")
        self.assertEqual(listing.source_url, "https://www.wobeco.com/woning/some-street-1")
        self.assertEqual(listing.title, "Some Street 1, 2611 AB Delft")
        self.assertEqual(listing.city, "Delft")
        self.assertEqual(listing.rent_price, 1100)
        self.assertEqual(listing.living_area_m2, 55)
        self.assertEqual(listing.rooms_total, 3)
        self.assertEqual(listing.bedrooms, 2)
        self.assertEqual(listing.raw_features["house_number"], "1A")

    def test_parking_is_skipped(self) -> None:
        for kind in ("Parkeergelegenheid", "Garage", "Berging", "Parkeerplaats"):
            item = {"data": {"id": 1, "property_type_1": kind, "price": 175}}
            self.assertIsNone(self.scraper.parse_item(item), kind)

    def test_item_without_id_is_skipped(self) -> None:
        self.assertIsNone(self.scraper.parse_item({"data": {"price": 1}}))
        self.assertIsNone(self.scraper.parse_item({"data": "x"}))

    def test_follows_total_pages_with_cap(self) -> None:
        with patch.object(self.scraper, "fetch_json", return_value=page(1, 7)) as fetch:
            self.scraper.search()
        self.assertEqual(fetch.call_count, 5)
        for n, call in enumerate(fetch.call_args_list):
            self.assertIn(f"pageNumber={n}&", call.args[0])

    def test_missing_total_pages_means_one_page(self) -> None:
        with patch.object(self.scraper, "fetch_json", return_value={"values": []}) as fetch:
            self.assertEqual(self.scraper.search(), [])
        self.assertEqual(fetch.call_count, 1)

    def test_non_list_values_raises(self) -> None:
        with patch.object(self.scraper, "fetch_json", return_value={"values": None, "page": {"totalPages": 3}}) as fetch:
            with self.assertRaises(ValueError):
                self.scraper.search()
        self.assertEqual(fetch.call_count, 1)

    def test_non_list_values_on_later_page_raises(self) -> None:
        pages = [page(1, 3), {"values": "x", "page": {"totalPages": 3}}]
        with patch.object(self.scraper, "fetch_json", side_effect=pages):
            with self.assertRaises(ValueError):
                self.scraper.search()

    def test_bad_total_pages_raises(self) -> None:
        for bad in ("3", 0, -1, None, True, 2.5):
            payload = {"values": [], "page": {"totalPages": bad}}
            with patch.object(self.scraper, "fetch_json", return_value=payload):
                if bad is None:
                    self.assertEqual(self.scraper.search(), [])
                else:
                    with self.assertRaises(ValueError, msg=repr(bad)):
                        self.scraper.search()

    def test_truncation_is_logged(self) -> None:
        with patch.object(self.scraper, "fetch_json", return_value=page(1, 7)):
            with self.assertLogs("src.scrapers.sites.wobeco", level="WARNING"):
                self.scraper.search()

    def test_dedupes_across_pages(self) -> None:
        with patch.object(self.scraper, "fetch_json", return_value=page(2, 2)):
            self.assertEqual(len(self.scraper.search()), 2)

    def test_query_has_no_price_or_type_filters(self) -> None:
        url = self.scraper.query_url(0)
        for gone in ("tmp_price", "tmp_property_type_1", "tmp_surface", "tmp_num_bedrooms"):
            self.assertNotIn(gone, unquote(url))
        self.assertIn("pageSize=100", url)
        self.assertIn("language=DUTCH", url)
        self.assertIn("tmp_forrent", unquote(url))
