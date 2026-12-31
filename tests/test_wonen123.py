from __future__ import annotations

import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import httpx
from bs4 import BeautifulSoup

from src.bot.listing_actions import CUSTOM_ID_LIMIT, NOT_INTERESTED, action_custom_id
from src.config import Settings
from src.filtering.municipalities import municipality_for_place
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
        self.assertEqual(first.source_listing_id, "1902-19")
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
        self.assertEqual(by_id["291-43"].city, "Assendelft")

    def test_decodes_diacritics_and_date(self) -> None:
        listing = fixture_by_id(self.scraper)["1-19"]
        self.assertEqual(listing.title, "Kolonel Michaëlstraat")
        self.assertEqual(listing.living_area_m2, 95)
        self.assertEqual(listing.rent_price, 2250)
        self.assertEqual(listing.bedrooms, 3)
        self.assertEqual(listing.available_from, "2027-03-01")
        self.assertTrue(listing.is_available)

    def test_unavailable_status(self) -> None:
        by_id = fixture_by_id(self.scraper)
        self.assertFalse(by_id["1902-19"].is_available)  # In optie
        self.assertFalse(by_id["1876-19"].is_available)  # Verhuurd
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

    @staticmethod
    def slugs(*keys: str, minute: int = 0) -> list[str]:
        scraper = Wonen123Scraper(Mock(spec=Settings), SearchScope(frozenset(keys)))
        scraper.clock = lambda: minute * 60.0
        return scraper.city_slugs()

    def test_city_slugs(self) -> None:
        self.assertEqual(self.slugs("delft", "zoetermeer"), ["delft", "zoetermeer"])
        # Den Haag's listings are stored as "Den Haag ('s-Gravenhage)"; the page search matches that.
        self.assertEqual(self.slugs("den-haag"), ["s-gravenhage"])
        self.assertEqual(self.slugs(), ["s-gravenhage"])
        self.assertEqual(self.slugs("not-a-municipality"), ["s-gravenhage"])

    def test_parenthetical_suffix_is_stripped(self) -> None:
        self.assertEqual(self.slugs("rijswijk"), ["rijswijk"])  # main place "Rijswijk (ZH)"

    def test_override_maps_to_several_slugs(self) -> None:
        self.assertEqual(self.slugs("leidschendam-voorburg"), ["leidschendam", "voorburg"])
        self.assertEqual(self.slugs("pijnacker-nootdorp"), ["nootdorp", "pijnacker"])

    def test_large_scope_rotates_through_every_slug(self) -> None:
        keys = ("delft", "den-haag", "leidschendam-voorburg", "pijnacker-nootdorp", "rijswijk", "zoetermeer")
        expected = {"delft", "s-gravenhage", "leidschendam", "voorburg", "pijnacker", "nootdorp", "rijswijk", "zoetermeer"}
        seen: set[str] = set()
        windows = []
        for window in range(len(expected)):
            run = self.slugs(*keys, minute=window * 20 + 7)
            self.assertEqual(len(run), 5)
            self.assertEqual(len(set(run)), 5)
            windows.append(tuple(run))
            seen.update(run)
        self.assertEqual(seen, expected)
        self.assertEqual(len(set(windows)), len(expected))  # each 20-minute window reads a different set
        self.assertEqual(self.slugs(*keys, minute=0), self.slugs(*keys, minute=19))

    def test_listing_city_of_den_haag_matches_the_municipality(self) -> None:
        html = card(path="den+haag+%27s-gravenhage/appartement/hoogeveenlaan-1900-19").replace(
            "Delft, <span", "Den Haag ('s-Gravenhage), <span"
        )
        listing = self.scraper.parse_page(page(html))[0]
        self.assertEqual(listing.city, "Den Haag ('s-Gravenhage)")
        self.assertEqual(municipality_for_place(listing.city), "den-haag")

    def test_id_is_object_and_office_number(self) -> None:
        listing = self.scraper.parse_page(page(card(path="delft/appartement/koornmarkt-1902-19")))[0]
        self.assertEqual(listing.source_listing_id, "1902-19")

    def test_id_without_number_falls_back_to_a_short_path(self) -> None:
        short = self.scraper.parse_page(page(card(path="delft/appartement/koornmarkt")))[0]
        self.assertEqual(short.source_listing_id, "delft/appartement/koornmarkt")
        long_path = "delft/appartement/" + "heel+lange+straatnaam+" * 6 + "x"
        listing = self.scraper.parse_page(page(card(path=long_path)))[0]
        self.assertTrue(listing.source_listing_id.startswith("h"))
        self.assertLessEqual(len(listing.source_listing_id), 17)
        again = self.scraper.parse_page(page(card(path=long_path)))[0]
        self.assertEqual(listing.source_listing_id, again.source_listing_id)
        self.assertLessEqual(len(action_custom_id(NOT_INTERESTED, listing.ref())), CUSTOM_ID_LIMIT)

    def test_warns_when_a_city_has_more_than_one_page(self) -> None:
        scraper = Wonen123Scraper(Mock(spec=Settings), SearchScope(frozenset({"delft"})))
        paged = BeautifulSoup(
            str(page(card())) + '<div class="productBrowser"><span class="productBrowserCurrentPage">1</span>/3</div>',
            "html.parser",
        )
        with patch.object(scraper, "fetch_soup", return_value=paged), self.assertLogs(
            "src.scrapers.sites.zoliveff", level="WARNING"
        ) as logs:
            scraper.search(max_retries=0)
        self.assertTrue(any("3 pages" in line for line in logs.output))

    def test_fixture_single_page_does_not_warn(self) -> None:
        scraper = Wonen123Scraper(Mock(spec=Settings), SearchScope(frozenset({"delft"})))
        soup = BeautifulSoup(FIXTURE.read_text(encoding="utf-8"), "html.parser")
        with patch.object(scraper, "fetch_soup", return_value=soup), patch(
            "src.scrapers.sites.zoliveff.logger"
        ) as log:
            scraper.search(max_retries=0)
        log.warning.assert_not_called()

    def test_does_not_import_the_mvgm_scraper(self) -> None:
        import src.scrapers.sites.zoliveff as module

        self.assertFalse(hasattr(module, "MvgmScraper"))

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
            ["/huurwoningen/in/delft", "/huurwoningen/in/s-gravenhage"],
        )
        self.assertEqual(
            sorted(item.source_listing_id for item in result),
            ["1-19", "2-19", "3-19"],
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
        self.assertEqual([item.source_listing_id for item in result], ["3-19"])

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
