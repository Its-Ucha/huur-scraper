from __future__ import annotations

import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from bs4 import BeautifulSoup

from src.config import Settings
from src.scrapers.sites.interhouse import InterhouseScraper


FIXTURE = Path(__file__).parent / "fixtures" / "interhouse" / "results_page1.html"

CARD = """
<li class="col _desktop-4"><a class="c-result-item building-result" href="https://interhouse.nl/vastgoed/{path}/">
  <div class="c-result-item__content">
    <div class="c-result-item__main">
      <h3 class="c-result-item__title">
        <span class="c-result-item__title-type">{kind} Te huur</span>
        <span class="c-result-item__title-address">{street}</span>
      </h3>
      <p class="c-result-item__location-label">Delft</p>
      <div class="c-result-item__data-table">
        <div class="c-result-item__data-table-item"><p class="c-result-item__data-value"><span class="building-status"> {status} </span></p></div>
        <div class="c-result-item__data-table-item"><p class="c-result-item__data-value">Ca.  68 m<sup>2</sup></p></div>
        <div class="c-result-item__data-table-item"><p class="c-result-item__data-value">{kind}</p></div>
        <div class="c-result-item__data-table-item"><p class="c-result-item__data-value">2</p></div>
        <div class="c-result-item__data-table-item"><p class="c-result-item__data-value">01-03-2027</p></div>
      </div>
    </div>
    <div class="c-result-item__footer">
      <div class="c-result-item__price">
        <p class="c-result-item__price-label">{price}</p>
        <small class="c-result-item__price-notes">Exclusief voorzieningen</small>
      </div>
    </div>
  </div>
</a></li>
"""


def page(*cards: str, total: int | None = None) -> BeautifulSoup:
    total = len(cards) if total is None else total
    html = f'<ul class="display-grid">{"".join(cards)}</ul><input id="totalResults" type="hidden" value="{total}">'
    return BeautifulSoup(html, "html.parser")


def card(
    *,
    path: str = "huur/delft/appartement/koornmarkt",
    kind: str = "Appartement",
    street: str = "Koornmarkt",
    status: str = "Beschikbaar",
    price: str = "\u20ac 1.250 p/mnd",
    city: str = "Delft",
) -> str:
    html = CARD.format(path=path, kind=kind, street=street, status=status, price=price)
    return html.replace(">Delft</p>", f">{city}</p>")


class InterhouseScraperTests(unittest.TestCase):
    def setUp(self) -> None:
        self.scraper = InterhouseScraper(Mock(spec=Settings))

    def test_parse_listing_fields(self) -> None:
        soup = BeautifulSoup(FIXTURE.read_text(encoding="utf-8"), "html.parser")
        listings = self.scraper.parse_page(soup)
        self.assertEqual(len(listings), 4)
        first = listings[0]
        self.assertEqual(first.source_site, "interhouse")
        self.assertEqual(first.source_listing_id, "eindhoven/appartement/meergras")
        self.assertEqual(first.source_url, "https://interhouse.nl/vastgoed/huur/eindhoven/appartement/meergras/")
        self.assertEqual(first.title, "Meergras")
        self.assertEqual(first.city, "Eindhoven")
        self.assertEqual(first.rent_price, 2250)
        self.assertEqual(first.living_area_m2, 95)
        self.assertEqual(first.available_from, "2027-02-01")
        self.assertIsNone(first.bedrooms)
        self.assertTrue(first.is_available)
        self.assertEqual(first.raw_features["price_notes"], "Exclusief voorzieningen")

    def test_decodes_diacritics(self) -> None:
        soup = BeautifulSoup(FIXTURE.read_text(encoding="utf-8"), "html.parser")
        by_id = {item.source_listing_id: item for item in self.scraper.parse_page(soup)}
        listing = by_id["naarden/woning/kolonel-michaelstraat"]
        self.assertEqual(listing.title, "Kolonel Micha\u00eblstraat")
        self.assertEqual(listing.city, "Naarden")

    def test_immediate_availability_has_no_date(self) -> None:
        soup = BeautifulSoup(FIXTURE.read_text(encoding="utf-8"), "html.parser")
        by_id = {item.source_listing_id: item for item in self.scraper.parse_page(soup)}
        self.assertIsNone(by_id["rotterdam/appartement/attleestraat"].available_from)

    def test_unavailable_status(self) -> None:
        for status in ("Verhuurd o.v.", "Verhuurd", "Onder optie", "Gereserveerd", "Onder bod"):
            with self.subTest(status=status):
                listings = self.scraper.parse_page(page(card(status=status)))
                self.assertEqual(len(listings), 1)
                self.assertFalse(listings[0].is_available)

    def test_fixture_rented_card_is_unavailable(self) -> None:
        soup = BeautifulSoup(FIXTURE.read_text(encoding="utf-8"), "html.parser")
        by_id = {item.source_listing_id: item for item in self.scraper.parse_page(soup)}
        self.assertFalse(by_id["amersfoort/appartement/hellestraat"].is_available)

    def test_skips_sale_and_parking(self) -> None:
        sale_by_path = card(path="koop/delft/appartement/x")
        sale_by_price = card(path="huur/delft/appartement/y", price="\u20ac 650.000 k.k.")
        sale_von = card(path="huur/delft/appartement/y2", price="\u20ac 650.000 v.o.n.")
        parking = card(path="huur/delft/parkeerplaats/z", kind="Parkeerplaats", street="Z")
        garage = card(path="huur/delft/garagebox/w", kind="Garagebox", street="W")
        storage = card(path="huur/delft/berging/v", kind="Berging", street="V")
        for html in (sale_by_path, sale_by_price, sale_von, parking, garage, storage):
            self.assertEqual(self.scraper.parse_page(page(html)), [], html)

    def test_street_name_with_skip_word_is_kept(self) -> None:
        html = card(path="huur/delft/appartement/garagestraat", street="Garagestraat")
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
        self.assertEqual(self.scraper.parse_page(page()), [])

    def _paged(self, pages: list[BeautifulSoup], known: frozenset[str], full_read: bool) -> tuple[Mock, list]:
        self.scraper.known_ids = known
        self.scraper.full_read = full_read
        with patch.object(self.scraper, "fetch_results", side_effect=pages) as fetch:
            result = self.scraper.search(max_retries=0)
        return fetch, result

    @staticmethod
    def _numbered_pages(count: int = 5, total: int = 100) -> list[BeautifulSoup]:
        return [
            page(*[card(path=f"huur/delft/appartement/s{n}{i}", street=f"S{n}{i}") for i in range(2)], total=total)
            for n in range(1, count + 1)
        ]

    def test_stops_early_on_known_page(self) -> None:
        known = frozenset({"delft/appartement/s10", "delft/appartement/s11"})
        fetch, result = self._paged(self._numbered_pages(), known, full_read=False)
        self.assertEqual(fetch.call_count, 1)
        self.assertTrue(self.scraper.partial)
        self.assertEqual(len(result), 2)

    def test_keeps_reading_on_mixed_page(self) -> None:
        known = frozenset({"delft/appartement/s10"})
        fetch, result = self._paged(self._numbered_pages(), known, full_read=False)
        self.assertEqual(fetch.call_count, 3)
        self.assertFalse(self.scraper.partial)
        self.assertEqual(len(result), 6)

    def test_full_read_reads_every_page_of_the_total(self) -> None:
        known = frozenset({"delft/appartement/s10", "delft/appartement/s11"})
        # 198 results at 18 per page is 11 pages, under the 12-page cap.
        fetch, result = self._paged(self._numbered_pages(20, total=198), known, full_read=True)
        self.assertEqual([call.args[0] for call in fetch.call_args_list], list(range(1, 12)))
        self.assertFalse(self.scraper.partial)
        self.assertEqual(len(result), 22)

    def test_full_read_is_capped_and_logged(self) -> None:
        with self.assertLogs("src.scrapers.sites.interhouse", level="INFO") as logs:
            fetch, _result = self._paged(self._numbered_pages(20, total=900), frozenset(), full_read=True)
        self.assertEqual(fetch.call_count, InterhouseScraper.full_read_max_pages)
        self.assertEqual(InterhouseScraper.full_read_max_pages, 12)
        self.assertTrue(any("capped" in line for line in logs.output))

    def test_short_list_stops_at_its_last_page(self) -> None:
        fetch, result = self._paged(self._numbered_pages(5, total=20), frozenset(), full_read=False)
        self.assertEqual(fetch.call_count, 2)
        self.assertEqual(len(result), 4)

    def test_city_district_goes_to_raw_features(self) -> None:
        listing = self.scraper.parse_page(page(card(city="Amsterdam - Zuid")))[0]
        self.assertEqual(listing.city, "Amsterdam")
        self.assertEqual(listing.raw_features["district"], "Zuid")
        plain = self.scraper.parse_page(page(card()))[0]
        self.assertEqual(plain.city, "Delft")
        self.assertNotIn("district", plain.raw_features)

    def test_skips_bog(self) -> None:
        self.assertEqual(self.scraper.parse_page(page(card(path="huur/delft/bog/x", kind="BOG"))), [])

    def test_does_not_import_the_mvgm_scraper(self) -> None:
        import src.scrapers.sites.interhouse as module

        self.assertFalse(hasattr(module, "MvgmScraper"))

    def test_posts_the_pages_own_ajax_request(self) -> None:
        response = Mock(text="<ul></ul><input id='totalResults' value='0'>")
        with patch.object(self.scraper, "request_with_backoff", return_value=response) as request:
            self.scraper.fetch_results(2, max_retries=1)
        args, kwargs = request.call_args
        self.assertEqual(args, ("POST", "https://interhouse.nl/wp-admin/admin-ajax.php"))
        self.assertEqual(kwargs["form_data"]["action"], "building_results_action")
        self.assertIn("offer=huur", kwargs["form_data"]["query"])
        self.assertIn("paging=2", kwargs["form_data"]["query"])


if __name__ == "__main__":
    unittest.main()
