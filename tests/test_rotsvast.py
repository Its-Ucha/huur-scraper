from __future__ import annotations

import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import httpx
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

    def test_available_from_date(self) -> None:
        dated = card().replace("Direct beschikbaar", "Beschikbaar vanaf 01-02-2027")
        self.assertEqual(self.scraper.parse_page(page(dated))[0].available_from, "2027-02-01")
        self.assertIsNone(self.scraper.parse_page(page(card()))[0].available_from)

    def test_kk_inside_a_word_is_not_a_sale_price(self) -> None:
        listings = self.scraper.parse_page(page(card(price="&euro;1.250 p.m. (dakkapel)")))
        self.assertEqual([item.rent_price for item in listings], [1250])

    @staticmethod
    def numbered(n: int, *, label: str = "Topwoning") -> BeautifulSoup:
        return page(*[card(slug=f"s-delft-h{n}0{i}", title=f"S{n}{i}", label=label) for i in range(2)])

    def _search(self, pages: list, *, known: frozenset[str] = frozenset(), full_read: bool) -> tuple[Mock, list]:
        self.scraper.known_ids = known
        self.scraper.full_read = full_read
        with patch.object(self.scraper, "fetch_soup", side_effect=pages) as fetch:
            result = self.scraper.search(max_retries=2)
        return fetch, result

    @staticmethod
    def _status_error(status: int) -> httpx.HTTPStatusError:
        request = httpx.Request("GET", "https://www.rotsvast.nl/huren/page/9/")
        response = httpx.Response(status, request=request, text="rv_guard" if status == 503 else "")
        return httpx.HTTPStatusError(str(status), request=request, response=response)

    def test_known_promoted_first_page_does_not_stop_the_read(self) -> None:
        # Promoted cards ("Topwoning") lead the list, so an all-known page 1 says nothing about page 2.
        pages = [self.numbered(1), self.numbered(2, label="Nieuw"), self.numbered(3)]
        fetch, result = self._search(pages, known=frozenset({"h100", "h101"}), full_read=False)
        self.assertEqual(fetch.call_count, 3)
        self.assertIn("h200", {item.source_listing_id for item in result})
        self.assertEqual(len(result), 6)
        self.assertTrue(self.scraper.partial)  # never a full read, so the runner touches the rest
        self.assertEqual(
            [call.args[0] for call in fetch.call_args_list], ["/huren/", "/huren/page/2/", "/huren/page/3/"]
        )

    def test_full_read_reads_full_read_max_pages(self) -> None:
        pages = [self.numbered(n) for n in range(1, 20)]
        fetch, result = self._search(pages, full_read=True)
        self.assertEqual(fetch.call_count, RotsvastScraper.full_read_max_pages)
        self.assertEqual(RotsvastScraper.full_read_max_pages, 12)
        self.assertEqual(len(result), 24)
        self.assertFalse(self.scraper.partial)

    def test_404_past_the_last_page_ends_the_read(self) -> None:
        pages = [self.numbered(1), self.numbered(2), self._status_error(404)]
        fetch, result = self._search(pages, full_read=True)
        self.assertEqual(fetch.call_count, 3)
        self.assertEqual(len(result), 4)
        self.assertFalse(self.scraper.partial)

    def test_guard_page_on_a_later_page_ends_the_read_without_retries(self) -> None:
        pages = [self.numbered(1), self.numbered(2), self._status_error(503)]
        fetch, result = self._search(pages, full_read=True)
        self.assertEqual(len(result), 4)
        self.assertEqual([call.kwargs["max_retries"] for call in fetch.call_args_list], [2, 0, 0])

    def test_first_page_errors_still_raise(self) -> None:
        for status in (404, 503):
            with self.subTest(status=status):
                with self.assertRaises(httpx.HTTPStatusError):
                    self._search([self._status_error(status)], full_read=True)

    def test_page_of_only_skipped_cards_does_not_end_the_read(self) -> None:
        parking = page(card(slug="parkeerplaats-delft-h900", title="Parkeerplaats"))
        fetch, result = self._search([self.numbered(1), parking, self.numbered(3)], full_read=False)
        self.assertEqual(fetch.call_count, 3)
        self.assertEqual(len(result), 4)

    def test_empty_page_ends_the_read(self) -> None:
        fetch, result = self._search([self.numbered(1), page(), self.numbered(3)], full_read=True)
        self.assertEqual(fetch.call_count, 2)
        self.assertEqual(len(result), 2)
        self.assertFalse(self.scraper.partial)


if __name__ == "__main__":
    unittest.main()
