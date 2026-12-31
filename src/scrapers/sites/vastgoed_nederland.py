from __future__ import annotations

import logging
import re
from urllib.parse import parse_qs, urlparse

import httpx
from bs4 import BeautifulSoup, Tag

from src.models.listing import Listing
from src.scrapers.base import BaseScraper
from src.scrapers.sites.city_slugs import CitySlugMixin


logger = logging.getLogger(__name__)

_ID_RE = re.compile(r"/woning-(\d+)")
_AREA_RE = re.compile(r"(\d+)\s*m")
_FOUND_RE = re.compile(r"(\d+)\s+huurwoningen\s+gevonden")
_SALE_PRICE_RE = re.compile(r"(?<![a-z])(?:k\.k\.|v\.o\.n\.)")
_SKIP_WORDS = ("parkeer", "garage", "berging")
_UNAVAILABLE_WORDS = ("verhuurd", "gereserveerd", "optie", "onder bod")


class VastgoedNederlandScraper(CitySlugMixin, BaseScraper):
    """Vastgoed Nederland's rental pages per city (/huurwoningen/<slug>): one site, many agencies.

    The cards are server-rendered, 17 per page. Sorted by `datum_aanmelding` descending
    (newest first, recon 2026-12-31), so a normal run stops a city at the first page with nothing
    new. The slug is a search on the place name (recon found a place per slug). A full read reads every
    slug of the scope (at most `max_full_read_cities`, without rotation) and each city up to
    `full_read_max_pages` pages; a cut is logged and the read still counts as a full read.
    """

    source_name = "vastgoed_nederland"
    base_url = "https://www.vastgoednederland.nl"
    city_path = "/huurwoningen/{slug}"
    sort_params = {"o": "datum_aanmelding", "d": "desc"}
    stops_early = True
    max_pages = 3
    full_read_max_pages = 8
    max_full_read_cities = 10
    # From recon 2026-12-31: "s-gravenhage" finds Den Haag's listings, and Leidschendam,
    # Voorburg and Pijnacker are separate places; "nootdorp" is a valid slug with no listings then.
    slug_overrides = {
        "den-haag": ("s-gravenhage",),
        "leidschendam-voorburg": ("leidschendam", "voorburg"),
        "pijnacker-nootdorp": ("pijnacker", "nootdorp"),
    }

    def search(self, max_retries: int = 2) -> list[Listing]:
        unique: dict[str, Listing] = {}
        # A capped full read is still a full read (the runner stamps it); only normal runs are partial.
        partial = not self.full_read
        if self.full_read:
            every = self.city_slugs(rotate=False)
            slugs = every[: self.max_full_read_cities]
            if len(slugs) < len(every):
                logger.info("%s: full read cut to %d of %d cities", self.source_name, len(slugs), len(every))
        else:
            slugs = self.city_slugs()
        missing: list[str] = []
        limit = self.page_limit()
        for slug in slugs:
            total_pages = 1
            for page in range(1, limit + 1):
                params = dict(self.sort_params)
                if page > 1:
                    params["p"] = str(page)
                try:
                    soup = self.fetch_soup(self.city_path.format(slug=slug), max_retries=max_retries, params=params)
                except httpx.HTTPStatusError as exc:
                    if exc.response.status_code != 404:
                        raise
                    if page == 1:
                        logger.warning("%s: city page for slug %r returned 404, skipping it", self.source_name, slug)
                        missing.append(slug)
                    else:
                        logger.info("%s: %r page %d answered 404, reading stops there", self.source_name, slug, page)
                    break
                if page == 1:
                    total_pages = self.page_count(soup)
                try:
                    listings = self.parse_page(soup)
                except ValueError:
                    if page == 1:
                        raise
                    logger.warning("%s: %r page %d has no listing grid, reading stops there", self.source_name, slug, page)
                    break
                for listing in listings:
                    unique.setdefault(listing.source_listing_id, listing)
                if page >= total_pages:
                    break
                if not self.full_read and listings and all(
                    item.source_listing_id in self.known_ids for item in listings
                ):
                    break
                if page == limit:
                    logger.info(
                        "%s: %r has %d pages, only the first %d were read", self.source_name, slug, total_pages, limit
                    )
        # Every city 404ing means the URL scheme changed, not that one slug is wrong.
        if missing and len(missing) == len(slugs):
            raise ValueError(f"{self.source_name}: every city page returned 404 ({', '.join(missing)})")
        self.partial = partial
        return list(unique.values())

    @staticmethod
    def page_count(soup: BeautifulSoup) -> int:
        pages = 1
        for link in soup.select(".pagination a[href]"):
            values = parse_qs(urlparse(link["href"]).query).get("p", [])
            for value in values:
                if value.isdigit():
                    pages = max(pages, int(value))
        return pages

    def parse_page(self, soup: BeautifulSoup) -> list[Listing]:
        grid = soup.select_one("#propertiesWrapper")
        if grid is None:
            # A city without listings has no grid, only the "0 huurwoningen gevonden" heading.
            found = _FOUND_RE.search(self._text(soup.select_one("h1")))
            if found and found.group(1) == "0":
                return []
            raise ValueError(f"{self.source_name}: listing grid not found; the page layout changed")
        listings = []
        for card in grid.select("a.propertyLink"):
            listing = self.parse_card(card)
            if listing is not None:
                listings.append(listing)
        return listings

    def parse_card(self, card: Tag) -> Listing | None:
        href = card.get("href", "")
        match = _ID_RE.search(href)
        if not match:
            return None
        listing_id = match.group(1)

        street = self._text(card.select_one(".street"))
        if any(word in street.lower() for word in _SKIP_WORDS):
            return None
        price_text = self._text(card.select_one(".price"))
        if _SALE_PRICE_RE.search(price_text.lower()):
            return None
        rent = self.parse_price(price_text) if "€" in price_text else None

        area = None
        beds = ""
        for item in card.select(".bottom li"):
            text = self._text(item)
            if item.select_one(".icon-meter"):
                area_match = _AREA_RE.search(text)
                area = int(area_match.group(1)) if area_match else None
            elif item.select_one(".icon-bed"):
                count = self.parse_int(text)
                beds = "" if count is None else str(count)

        label = self._text(card.select_one(".label"))
        unavailable = any(word in label.lower() for word in _UNAVAILABLE_WORDS)
        raw_features: dict[str, str] = {}
        for key, value in (
            ("label", label),
            ("broker", self._text(card.select_one(".broker"))),
            ("energy_label", self._text(card.select_one(".energielabel"))),
            ("beds", beds),
        ):
            if value:
                raw_features[key] = value

        return Listing(
            source_site=self.source_name,
            source_listing_id=listing_id,
            source_url=self.absolute_url(href),
            title=street or f"{self.source_name} listing {listing_id}",
            city=self._text(card.select_one(".city")) or None,
            rent_price=rent,
            living_area_m2=area,
            rooms_total=None,
            bedrooms=None,
            available_from=None,
            raw_features=raw_features,
            is_available=False if unavailable else self.map_status_to_available(label or None, default=True),
            listing_status=label.lower() or "te huur",
        )
