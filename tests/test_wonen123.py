from __future__ import annotations

import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import httpx
from bs4 import BeautifulSoup

from src.config import Settings
from src.scrapers.scope import SearchScope
from src.scrapers.sites.wonen123 import Wonen123Scraper


FIXTURE = Path(__file__).parent / "fixtures" / "123wonen" / "delft_page1.html"

CARD = """
<div class="col-xs-12">
<div class="pandlist-container" onclick="location.href='https://www.123wonen.nl/huur/{path}';">
  <div class="pand-slogan"><span>Slogan</span></div>
  <div class="pand-price">{price}</div>
  <div class="row"><div class="col-md-5 col-sm-5 col-xs-12">{status}</div>
  <div class="col-md-5 col-sm-7 col-xs-12">
    <div class="pand-title">Delft, <span class="pand-address">{street}</span></div>
    <div class="pand-specs"><ul>
      <li><span>Type</span><span>{kind}</span></li>
      <li><span>Slaapkamers</span><span>2 </span></li>
      <li><span>Woonoppervlakte</span><span>68 m&sup2;</span></li>
      <li><span>Beschikbaarheid</span><span>Per direct</span></li>
    </ul></div>
    <a href="https://www.123wonen.nl/huur/{path}" class="textlink-design orange">Details</a>
  </div></div>
</div></div>
"""


def page(*cards: str) -> BeautifulSoup:
    html = f'<div class="json-objects"><div class="row pandlist">{"".join(cards)}</div></div>'
    return BeautifulSoup(html, "html.parser")


def card(
    *,
    path: str = "delft/appartement/koornmarkt-1-19",
    kind: str = "Appartement",
    street: str = "Koornmarkt",
    status: str = "",
    price: str = "&euro; 1.250,-<span>p/mnd</span>",
) -> str:
    status_html = f'<span class="pand-status">{status}</span>' if status else ""
    return CARD.format(path=path, kind=kind, street=street, status=status_html, price=price)


def fixture_by_id(scraper: Wonen123Scraper) -> dict:
    soup = BeautifulSoup(FIXTURE.read_text(encoding="utf-8"), "html.parser")
    return {item.source_listing_id: item for item in scraper.parse_page(soup)}


class Wonen123ScraperTests(unittest.TestCase):
    def setUp(self) -> None:
        self.scraper = Wonen123Scraper(Mock(spec=Settings))

    def test_parse_listing_fields(self) -> None:
        soup = BeautifulSoup(FIXTURE.read_text(encoding="utf-8"), "html.parser")
        listings = self.scraper.parse_page(soup)
        self.assertEqual(len(listings), 6)
        first = listings[0]
        self.assertEqual(first.source_site, "123wonen")
        self.assertEqual(first.source_listing_id, "delft/appartement/brabantse+turfmarkt-1902-19")
        self.assertEqual(
            first.source_url, "https://www.123wonen.nl/huur/delft/appartement/brabantse+turfmarkt-1902-19"
        )
        self.assertEqual(first.title, "Brabantse Turfmarkt")
        self.assertEqual(first.city, "Delft")
        self.assertEqual(first.rent_price, 1971)
        self.assertEqual(first.living_area_m2, 50)
        self.assertEqual(first.bedrooms, 1)
        self.assertIsNone(first.available_from)
        self.assertEqual(first.raw_features["type"], "Appartement")

    def test_city_comes_from_the_card_not_the_search(self) -> None:
        by_id = fixture_by_id(self.scraper)
        self.assertEqual(by_id["assendelft/eengezinswoning/kralingen-291-43"].city, "Assendelft")

    def test_decodes_diacritics_and_date(self) -> None:
        listing = fixture_by_id(self.scraper)["delft/woning/kolonel+michaelstraat-1-19"]
        self.assertEqual(listing.title, "Kolonel Michaëlstraat")
        self.assertEqual(listing.living_area_m2, 95)
        self.assertEqual(listing.rent_price, 2250)
        self.assertEqual(listing.bedrooms, 3)
        self.assertEqual(listing.available_from, "2027-03-01")
        self.assertTrue(listing.is_available)

    def test_unavailable_status(self) -> None:
        by_id = fixture_by_id(self.scraper)
        self.assertFalse(by_id["delft/appartement/brabantse+turfmarkt-1902-19"].is_available)  # In optie
        self.assertFalse(by_id["delft/appartement/brabantse+turfmarkt-1876-19"].is_available)  # Verhuurd
        for status in ("Verhuurd", "In optie", "Onder optie", "Gereserveerd", "Onder bod"):
            with self.subTest(status=status):
                listings = self.scraper.parse_page(page(card(status=status)))
                self.assertEqual(len(listings), 1)
                self.assertFalse(listings[0].is_available)

    def test_card_without_status_is_available(self) -> None:
        listings = self.scraper.parse_page(page(card()))
        self.assertTrue(listings[0].is_available)

    def test_skips_sale_and_parking(self) -> None:
        sale_by_path = card(path="delft/appartement/x-1-19").replace("/huur/", "/koop/")
        sale_by_price = card(path="delft/appartement/y-1-19", price="&euro; 650.000,- k.k.")
        sale_von = card(path="delft/appartement/y2-1-19", price="&euro; 650.000 v.o.n.")
        parking = card(path="delft/parkeerplaats/z-1-19", kind="Parkeerplaats", street="Z")
        garage = card(path="delft/garagebox/w-1-19", kind="Garagebox", street="W")
        storage = card(path="delft/berging/v-1-19", kind="Berging", street="V")
        for html in (sale_by_path, sale_by_price, sale_von, parking, garage, storage):
            self.assertEqual(self.scraper.parse_page(page(html)), [], html)

    def test_street_name_with_skip_word_is_kept(self) -> None:
        html = card(path="delft/appartement/garagestraat-1-19", street="Garagestraat")
        listings = self.scraper.parse_page(page(html))
        self.assertEqual([item.title for item in listings], ["Garagestraat"])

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
        empty = BeautifulSoup(
            '<div class="row pandlist"><div class="col-xs-12 contentLayout">Geen resultaten gevonden.</div></div>',
            "html.parser",
        )
        self.assertEqual(self.scraper.parse_page(empty), [])

    def test_city_slugs(self) -> None:
        def slugs(*keys: str) -> list[str]:
            return Wonen123Scraper(Mock(spec=Settings), SearchScope(frozenset(keys))).city_slugs()

        self.assertEqual(slugs("den-haag", "delft", "leidschendam-voorburg"), ["delft", "den-haag", "leidschendam"])
        self.assertEqual(slugs(), ["den-haag"])
        self.assertEqual(slugs("not-a-municipality"), ["den-haag"])
        many = slugs("delft", "den-haag", "leiden", "gouda", "katwijk", "lisse", "maassluis")
        self.assertEqual(len(many), 5)
        self.assertEqual(many, sorted(many))

    def test_search_reads_one_page_per_city_and_dedupes(self) -> None:
        scraper = Wonen123Scraper(Mock(spec=Settings), SearchScope(frozenset({"delft", "den-haag"})))
        pages = [
            page(card(path="delft/appartement/a-1-19"), card(path="delft/appartement/shared-2-19")),
            page(card(path="delft/appartement/shared-2-19"), card(path="den-haag/appartement/b-3-19")),
        ]
        with patch.object(scraper, "fetch_soup", side_effect=pages) as fetch:
            result = scraper.search(max_retries=0)
        self.assertEqual(
            [call.args[0] for call in fetch.call_args_list],
            ["/huurwoningen/in/delft", "/huurwoningen/in/den-haag"],
        )
        self.assertEqual(
            sorted(item.source_listing_id for item in result),
            ["delft/appartement/a-1-19", "delft/appartement/shared-2-19", "den-haag/appartement/b-3-19"],
        )

    @staticmethod
    def _not_found() -> httpx.HTTPStatusError:
        request = httpx.Request("GET", "https://www.123wonen.nl/x")
        return httpx.HTTPStatusError("404", request=request, response=httpx.Response(404, request=request))

    def test_search_skips_a_city_that_404s(self) -> None:
        scraper = Wonen123Scraper(Mock(spec=Settings), SearchScope(frozenset({"delft", "den-haag"})))
        good = page(card(path="den-haag/appartement/b-3-19"))
        with patch.object(scraper, "fetch_soup", side_effect=[self._not_found(), good]):
            result = scraper.search(max_retries=0)
        self.assertEqual([item.source_listing_id for item in result], ["den-haag/appartement/b-3-19"])

    def test_search_raises_when_every_city_404s(self) -> None:
        scraper = Wonen123Scraper(Mock(spec=Settings), SearchScope(frozenset({"delft", "den-haag"})))
        with patch.object(scraper, "fetch_soup", side_effect=[self._not_found(), self._not_found()]):
            with self.assertRaises(ValueError):
                scraper.search(max_retries=0)

    def test_search_does_not_swallow_server_errors(self) -> None:
        scraper = Wonen123Scraper(Mock(spec=Settings))
        request = httpx.Request("GET", "https://www.123wonen.nl/x")
        error = httpx.HTTPStatusError("500", request=request, response=httpx.Response(500, request=request))
        with patch.object(scraper, "fetch_soup", side_effect=error):
            with self.assertRaises(httpx.HTTPStatusError):
                scraper.search(max_retries=0)


if __name__ == "__main__":
    unittest.main()
