from __future__ import annotations

import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from bs4 import BeautifulSoup

from src.config import Settings
from src.scrapers.sites.rotsvast import RotsvastScraper


FIXTURE = Path(__file__).parent / "fixtures" / "rotsvast" / "huren_page1.html"

CARD = """
<a href="https://www.rotsvast.nl/{section}/{slug}/" class="card card--house ">
  <div class="card-house__label"><span class="label ">{label}</span></div>
  <div class="card-house__content">
    <div class="card-house__text">Delft</div>
    <div class="card-house__title">{title}</div>
    <ul class="card-house__list list-style-none">
      <li><i class="icon-surface"></i>68 m\u00b2</li>
      <li><i class="icon-bed"></i>2</li>
      <li><i class="icon-clock"></i>Direct beschikbaar </li>
    </ul>
    <div class="card-house__text">{price}</div>
  </div>
</a>
"""


def page(*cards: str) -> BeautifulSoup:
    html = f'<div class="house-list__overview__items">{"".join(cards)}</div>'
    return BeautifulSoup(html, "html.parser")


def card(
    *,
    section: str = "huren",
    slug: str = "koornmarkt-delft-h1001",
    title: str = "Koornmarkt",
    label: str = "Topwoning",
    price: str = "&euro;1.250 p.m.",
) -> str:
    return CARD.format(section=section, slug=slug, title=title, label=label, price=price)


class RotsvastScraperTests(unittest.TestCase):
    def setUp(self) -> None:
        self.scraper = RotsvastScraper(Mock(spec=Settings))

    def test_parse_listing_fields(self) -> None:
        soup = BeautifulSoup(FIXTURE.read_text(encoding="utf-8"), "html.parser")
        listings = self.scraper.parse_page(soup)
        self.assertEqual(len(listings), 10)
        first = listings[0]
        self.assertEqual(first.source_site, "rotsvast")
        self.assertEqual(first.source_listing_id, "h1026320193")
        self.assertEqual(
            first.source_url,
            "https://www.rotsvast.nl/huren/melkfabriekstraat-eindhoven-h1026320193/",
        )
        self.assertEqual(first.title, "Melkfabriekstraat")
        self.assertEqual(first.city, "Eindhoven")
        self.assertEqual(first.rent_price, 1950)
        self.assertEqual(first.living_area_m2, 68)
        self.assertEqual(first.bedrooms, 2)
        self.assertTrue(first.is_available)

    def test_unavailable_status(self) -> None:
        for label in ("Verhuurd", "Onder optie", "Gereserveerd"):
            with self.subTest(label=label):
                listings = self.scraper.parse_page(page(card(label=label)))
                self.assertEqual(len(listings), 1)
                self.assertFalse(listings[0].is_available)

    def test_skips_sale_and_parking(self) -> None:
        sale_by_path = card(section="wonen/object", slug="x-delft")
        sale_by_price = card(slug="y-delft-h1002", price="&euro;650.000 k.k.")
        parking = card(slug="parkeerplaats-delft-h1003", title="Parkeerplaats")
        garage = card(slug="z-delft-h1004", title="Garagebox")
        storage = card(slug="w-delft-h1005", title="Berging")
        for html in (sale_by_path, sale_by_price, parking, garage, storage):
            self.assertEqual(self.scraper.parse_page(page(html)), [], html)

    def test_skips_handlebars_template(self) -> None:
        template = card(slug="{{ url }}", title="{{ straat }}", price="{{ Prijs }}")
        self.assertEqual(self.scraper.parse_page(page(template)), [])

    def test_price_on_request(self) -> None:
        for price in ("Prijs op aanvraag", ""):
            with self.subTest(price=price):
                listings = self.scraper.parse_page(page(card(price=price)))
                self.assertEqual(len(listings), 1)
                self.assertIsNone(listings[0].rent_price)

    def test_missing_container_raises(self) -> None:
        with self.assertRaises(ValueError):
            self.scraper.parse_page(BeautifulSoup("<html><body>nope</body></html>", "html.parser"))

    def test_empty_container_is_ok(self) -> None:
        self.assertEqual(self.scraper.parse_page(page()), [])

    def _paged(self, known: frozenset[str], full_read: bool) -> tuple[Mock, list]:
        self.scraper.known_ids = known
        self.scraper.full_read = full_read
        pages = [
            page(*[card(slug=f"s-delft-h{n}0{i}", title=f"S{i}") for i in range(2)])
            for n in range(1, 6)
        ]
        with patch.object(self.scraper, "fetch_soup", side_effect=pages) as fetch, patch.object(
            self.scraper, "jitter_sleep"
        ):
            result = self.scraper.search(max_retries=0)
        return fetch, result

    def test_stops_early_on_known_page(self) -> None:
        fetch, result = self._paged(frozenset({"h101", "h100"}), full_read=False)
        self.assertEqual(fetch.call_count, 1)
        self.assertTrue(self.scraper.partial)
        self.assertEqual(len(result), 2)

    def test_full_read_fetches_max_pages(self) -> None:
        fetch, result = self._paged(frozenset({"h101", "h100"}), full_read=True)
        self.assertEqual(fetch.call_count, 3)
        self.assertFalse(self.scraper.partial)
        self.assertEqual(len(result), 6)
        urls = [call.args[0] for call in fetch.call_args_list]
        self.assertEqual(
            urls,
            [
                "/huren/",
                "/huren/page/2/",
                "/huren/page/3/",
            ],
        )


if __name__ == "__main__":
    unittest.main()
