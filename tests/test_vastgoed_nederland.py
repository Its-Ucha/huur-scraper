from __future__ import annotations

import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import httpx
from bs4 import BeautifulSoup

from src.config import Settings
from src.filtering.municipalities import municipality_for_place
from src.scrapers.scope import SearchScope
from src.scrapers.sites.vastgoed_nederland import VastgoedNederlandScraper


FIXTURES = Path(__file__).parent / "fixtures" / "vastgoed_nederland"

CARD = """
<div class="col-span-12"><a href="https://www.vastgoednederland.nl/{section}/delft/woning-{id}-{slug}" class="propertyLink">
<figure class="property">
  {label}
  <figcaption>
    <span class="street">{street}</span><br />
    <span class="city">Delft</span><br />
    <span class="price">{price}</span>
    <div class="bottom"><ul>
      <li><span class="icon icon-meter"></span> 68 m&sup2;</li>
      <li><span class="icon icon-bed"></span> 2</li>
    </ul><span class="energielabel energy-B"> B </span></div>
    <div class="broker hidden md:block">Test Makelaars</div>
  </figcaption>
</figure></a></div>
"""


def card(
    *,
    id: int = 1001,
    section: str = "huurwoningen",
    slug: str = "koornmarkt-1",
    street: str = "Koornmarkt 1",
    label: str = "",
    price: str = "&euro; 1.250,- p/m",
) -> str:
    label_html = f'<div class="label">{label}</div>' if label else ""
    return CARD.format(id=id, section=section, slug=slug, street=street, label=label_html, price=price)


def page(*cards: str, pages: int = 1, total: int | None = None) -> BeautifulSoup:
    links = "".join(
        f'<li class="page-item"><a class="page-link" href="https://www.vastgoednederland.nl/huurwoningen/delft?o=datum_aanmelding&amp;d=desc&amp;p={n}">{n}</a></li>'
        for n in range(2, pages + 1)
    )
    count = len(cards) if total is None else total
    html = (
        f"<h1>\n {count}\n   huurwoningen gevonden\n</h1>"
        f'<div id="propertiesWrapper" class="properties grid"><div class="grid">{"".join(cards)}</div>'
        f'<nav><ul class="pagination">{links}</ul></nav></div>'
    )
    return BeautifulSoup(html, "html.parser")


def numbered(n: int, *, pages: int = 3, count: int = 2) -> BeautifulSoup:
    return page(*[card(id=n * 100 + i, slug=f"s-{n}{i}", street=f"S{n}{i}") for i in range(count)], pages=pages)


def fixture(name: str) -> BeautifulSoup:
    return BeautifulSoup((FIXTURES / name).read_text(encoding="utf-8"), "html.parser")


def status_error(status: int) -> httpx.HTTPStatusError:
    request = httpx.Request("GET", "https://www.vastgoednederland.nl/huurwoningen/x")
    return httpx.HTTPStatusError(str(status), request=request, response=httpx.Response(status, request=request))


class ParseTests(unittest.TestCase):
    def setUp(self) -> None:
        self.scraper = VastgoedNederlandScraper(Mock(spec=Settings))

    def test_parses_den_haag_cards(self) -> None:
        listings = self.scraper.parse_page(fixture("den_haag.html"))
        self.assertEqual(len(listings), 17)
        first = listings[0]
        self.assertEqual(first.source_site, "vastgoed_nederland")
        self.assertEqual(first.source_listing_id, "684166")
        self.assertEqual(first.rent_price, 2150)
        self.assertEqual(first.living_area_m2, 103)
        self.assertEqual(first.city, "'s-Gravenhage")
        self.assertEqual(first.raw_features["broker"], "VERRA Makelaars")
        self.assertEqual(first.raw_features["beds"], "2")
        self.assertEqual(first.raw_features["energy_label"], "B")
        self.assertIsNone(first.bedrooms)
        self.assertTrue(first.source_url.startswith("https://www.vastgoednederland.nl/huurwoningen/"))
        self.assertTrue(first.source_url.endswith("woning-684166-zwolsestraat-352"))
        self.assertEqual(first.title, "Zwolsestraat 352")
        self.assertTrue(first.is_available)

    def test_onder_optie_is_unavailable(self) -> None:
        by_id = {item.source_listing_id: item for item in self.scraper.parse_page(fixture("zoetermeer.html"))}
        self.assertEqual(len(by_id), 4)
        self.assertFalse(by_id["677171"].is_available)
        self.assertEqual(by_id["677171"].raw_features["label"], "Onder optie")

    def test_nieuw_is_available(self) -> None:
        by_id = {item.source_listing_id: item for item in self.scraper.parse_page(fixture("zoetermeer.html"))}
        self.assertTrue(by_id["684072"].is_available)
        self.assertEqual(by_id["684072"].rent_price, 1750)

    def test_other_unavailable_labels(self) -> None:
        for label in ("Verhuurd", "Gereserveerd", "Onder bod", "Onder optie"):
            with self.subTest(label=label):
                (listing,) = self.scraper.parse_page(page(card(label=label)))
                self.assertFalse(listing.is_available)
        (plain,) = self.scraper.parse_page(page(card()))
        self.assertTrue(plain.is_available)

    def test_price_on_request_kept_with_none(self) -> None:
        for price in ("Prijs op aanvraag", ""):
            with self.subTest(price=price):
                (listing,) = self.scraper.parse_page(page(card(price=price)))
                self.assertIsNone(listing.rent_price)

    def test_parking_and_sale_cards_skipped(self) -> None:
        for street in ("Parkeerplaats 4", "GARAGEBOX 2", "Berging 3"):
            with self.subTest(street=street):
                self.assertEqual(self.scraper.parse_page(page(card(street=street))), [])
        self.assertEqual(self.scraper.parse_page(page(card(price="&euro; 450.000 k.k."))), [])
        self.assertEqual(self.scraper.parse_page(page(card(price="&euro; 450.000 v.o.n."))), [])

    def test_zero_results_page_returns_empty(self) -> None:
        self.assertEqual(self.scraper.parse_page(fixture("empty.html")), [])

    def test_page_without_grid_or_marker_raises(self) -> None:
        with self.assertRaises(ValueError):
            self.scraper.parse_page(BeautifulSoup("<html><body>nope</body></html>", "html.parser"))

    def test_page_count_reads_pagination(self) -> None:
        self.assertEqual(self.scraper.page_count(fixture("den_haag.html")), 5)
        self.assertEqual(self.scraper.page_count(fixture("delft.html")), 1)

    def test_gravenhage_resolves_to_den_haag(self) -> None:
        self.assertEqual(municipality_for_place("'s-Gravenhage"), "den-haag")


class SearchTests(unittest.TestCase):
    def setUp(self) -> None:
        self.scraper = VastgoedNederlandScraper(Mock(spec=Settings), SearchScope(frozenset({"delft"})))

    def _search(self, pages: list, *, known: frozenset[str] = frozenset(), full_read: bool = False):
        self.scraper.known_ids = known
        self.scraper.full_read = full_read
        with patch.object(self.scraper, "fetch_soup", side_effect=pages) as fetch:
            result = self.scraper.search(max_retries=2)
        return fetch, result

    def test_normal_run_stops_city_at_page_with_nothing_new(self) -> None:
        known = frozenset({"200", "201"})
        fetch, result = self._search([numbered(1, pages=5), numbered(2, pages=5), numbered(3, pages=5)], known=known)
        self.assertEqual(fetch.call_count, 2)
        self.assertEqual(len(result), 4)

    def test_normal_run_is_partial(self) -> None:
        self._search([numbered(1, pages=1)])
        self.assertTrue(self.scraper.partial)

    def test_single_page_city_makes_one_request(self) -> None:
        fetch, result = self._search([fixture("delft.html")], full_read=True)
        self.assertEqual(fetch.call_count, 1)
        self.assertEqual(len(result), 13)
        self.assertFalse(self.scraper.partial)

    def test_requests_use_sort_and_page_params(self) -> None:
        fetch, _ = self._search([numbered(1), numbered(2), numbered(3)])
        self.assertEqual(fetch.call_count, 3)
        first, second = fetch.call_args_list[0], fetch.call_args_list[1]
        self.assertEqual(first.args[0], "/huurwoningen/delft")
        self.assertEqual(first.kwargs["params"], {"o": "datum_aanmelding", "d": "desc"})
        self.assertNotIn("p", first.kwargs["params"])
        self.assertEqual(second.kwargs["params"], {"o": "datum_aanmelding", "d": "desc", "p": "2"})

    def test_full_read_reads_all_slugs_without_rotation(self) -> None:
        self.scraper.scope = SearchScope(frozenset({"delft", "den-haag", "rijswijk"}))
        self.scraper.max_cities = 1
        pages = [numbered(n, pages=1) for n in (1, 2, 3)]
        fetch, result = self._search(pages, full_read=True)
        self.assertEqual(
            [call.args[0] for call in fetch.call_args_list],
            ["/huurwoningen/delft", "/huurwoningen/rijswijk", "/huurwoningen/s-gravenhage"],
        )
        self.assertEqual(len(result), 6)
        self.assertFalse(self.scraper.partial)

    def test_full_read_reads_all_pages_up_to_the_cap(self) -> None:
        known = frozenset({"100", "101", "200", "201"})
        fetch, result = self._search([numbered(n, pages=3) for n in (1, 2, 3)], known=known, full_read=True)
        self.assertEqual(fetch.call_count, 3)  # known ids do not stop a full read
        self.assertFalse(self.scraper.partial)

    def test_full_read_page_cap_is_not_partial(self) -> None:
        self.assertEqual(VastgoedNederlandScraper.full_read_max_pages, 8)
        self.scraper.max_pages = self.scraper.full_read_max_pages = 2
        fetch, _ = self._search([numbered(1, pages=5), numbered(2, pages=5)], full_read=True)
        self.assertEqual(fetch.call_count, 2)
        self.assertFalse(self.scraper.partial)  # still a full read, so the runner stamps it

    def test_full_read_slug_cap_is_not_partial(self) -> None:
        self.scraper.scope = SearchScope(frozenset({"delft", "den-haag", "rijswijk"}))
        self.scraper.max_full_read_cities = 2
        fetch, _ = self._search([numbered(1, pages=1), numbered(2, pages=1)], full_read=True)
        self.assertEqual(fetch.call_count, 2)
        self.assertFalse(self.scraper.partial)

    def test_later_page_without_grid_ends_city(self) -> None:
        nogrid = BeautifulSoup("<html><body>oops</body></html>", "html.parser")
        fetch, result = self._search([numbered(1, pages=5), nogrid, numbered(3)], full_read=True)
        self.assertEqual(fetch.call_count, 2)
        self.assertEqual(len(result), 2)

    def test_page1_without_grid_raises(self) -> None:
        with self.assertRaises(ValueError):
            self._search([BeautifulSoup("<html><body>oops</body></html>", "html.parser")], full_read=True)

    def test_label_omitted_without_label(self) -> None:
        (plain,) = VastgoedNederlandScraper(Mock(spec=Settings)).parse_page(page(card()))
        self.assertNotIn("label", plain.raw_features)

    def test_page1_404_skips_city(self) -> None:
        self.scraper.scope = SearchScope(frozenset({"delft", "rijswijk"}))
        fetch, result = self._search([status_error(404), numbered(2, pages=1)], full_read=True)
        self.assertEqual(len(result), 2)

    def test_every_city_404_raises(self) -> None:
        self.scraper.scope = SearchScope(frozenset({"delft", "rijswijk"}))
        with self.assertRaises(ValueError):
            self._search([status_error(404), status_error(404)], full_read=True)

    def test_other_status_errors_raise(self) -> None:
        with self.assertRaises(httpx.HTTPStatusError):
            self._search([status_error(500)], full_read=True)

    def test_later_page_404_ends_city(self) -> None:
        fetch, result = self._search([numbered(1, pages=5), status_error(404), numbered(9)], full_read=True)
        self.assertEqual(fetch.call_count, 2)
        self.assertEqual(len(result), 2)
        self.assertFalse(self.scraper.partial)

    def test_den_haag_reads_s_gravenhage(self) -> None:
        self.scraper.scope = SearchScope(frozenset({"den-haag"}))
        fetch, _ = self._search([numbered(1, pages=1)])
        self.assertEqual(fetch.call_args_list[0].args[0], "/huurwoningen/s-gravenhage")


if __name__ == "__main__":
    unittest.main()
