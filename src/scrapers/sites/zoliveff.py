from __future__ import annotations

import hashlib
import logging
import re
import time

import httpx
from bs4 import BeautifulSoup, Tag

from src.filtering.municipalities import get_municipality
from src.models.listing import Listing
from src.scrapers.base import BaseScraper


logger = logging.getLogger(__name__)

_PATH_RE = re.compile(r"/huur/(.+?)/?$")
_AREA_RE = re.compile(r"(\d+)\s*m")
_DATE_RE = re.compile(r"\d{1,2}-\d{1,2}-\d{4}")
_ISO_RE = re.compile(r"\d{4}-\d{2}-\d{2}")
_OBJECT_ID_RE = re.compile(r"-(\d+)-(\d+)$")
_PAGES_RE = re.compile(r"\d+\s*/\s*(\d+)")
_SALE_PRICE_RE = re.compile(r"(?<![a-z])(?:k\.k\.|v\.o\.n\.)")
_SKIP_WORDS = ("parkeer", "garage", "berging")
_UNAVAILABLE_WORDS = ("verhuurd", "gereserveerd", "optie", "onder bod")


class ZoLiveFFScraper(BaseScraper):
    """Sites built on the "ZoLiveFF" CMS (123Wonen, Expat Rentals): server-rendered city pages.

    A city page (`city_path`) holds `.pandlist-container` cards, so the listings are in the HTML
    itself; the `assets/json/.../objects` URL the page references only fills the filter sidebar.
    The slug is a text search on the listing's stored city name, not a fixed city list (recon
    2026-12-31): "delft" also returns Assendelft, "s-gravenhage" returns "Den Haag
    ('s-Gravenhage)" but "den-haag" returns nothing, and an unknown slug is a 200 page with an
    empty list. So a slug must be a piece of the city name the site stores. One page per city
    in the search scope, no paging.
    """

    city_path = "/huurwoningen/in/{slug}"
    default_slug = "s-gravenhage"
    max_cities = 5
    # The scope is read in turns: the window advances every `rotate_minutes`.
    rotate_minutes = 20
    clock = staticmethod(time.time)
    # Municipality key -> the site's slugs, where the main place alone does not find its listings.
    slug_overrides: dict[str, tuple[str, ...]] = {}

    @staticmethod
    def place_slug(place: str) -> str:
        # "Rijswijk (ZH)" -> "rijswijk", "'s-Gravenhage" -> "s-gravenhage".
        name = re.sub(r"\s*\(.*?\)\s*", " ", place).strip().lower().replace("'", "")
        return re.sub(r"[^a-z0-9]+", "-", name).strip("-")

    def city_slugs(self) -> list[str]:
        slugs: set[str] = set()
        for key in self.scope.municipalities:
            if key in self.slug_overrides:
                slugs.update(self.slug_overrides[key])
                continue
            municipality = get_municipality(key)
            if municipality is None:
                continue
            slug = self.place_slug(municipality.main_place)
            if slug:
                slugs.add(slug)
        ordered = sorted(slugs)
        if not ordered:
            return [self.default_slug]
        if len(ordered) <= self.max_cities:
            return ordered
        # More cities than one run may read: take turns, so every city is read regularly.
        offset = (int(self.clock() // 60) // self.rotate_minutes) % len(ordered)
        chosen = (ordered[offset:] + ordered[:offset])[: self.max_cities]
        logger.info("%s: scope has %d cities, reading %s this run", self.source_name, len(ordered), chosen)
        return chosen

    def search(self, max_retries: int = 2) -> list[Listing]:
        unique: dict[str, Listing] = {}
        slugs = self.city_slugs()
        missing: list[str] = []
        for slug in slugs:
            try:
                soup = self.fetch_soup(self.city_path.format(slug=slug), max_retries=max_retries)
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code != 404:
                    raise
                logger.warning("%s: city page for slug %r returned 404, skipping it", self.source_name, slug)
                missing.append(slug)
                continue
            for listing in self.parse_page(soup):
                unique.setdefault(listing.source_listing_id, listing)
            pages = self.page_count(soup)
            if pages > 1:
                logger.warning(
                    "%s: city %r has %d pages of results; only the first is read", self.source_name, slug, pages
                )
        # Every city 404ing means the URL scheme changed, not that one slug is wrong.
        if missing and len(missing) == len(slugs):
            raise ValueError(f"{self.source_name}: every city page returned 404 ({', '.join(missing)})")
        return list(unique.values())

    def page_count(self, soup: BeautifulSoup) -> int:
        # The page browser reads "vorige 1/3 volgende".
        match = _PAGES_RE.search(self._text(soup.select_one(".productBrowser")))
        return int(match.group(1)) if match else 1

    @staticmethod
    def listing_id(path: str) -> str:
        """The object and office number at the end of the path ("...-1902-19"), stable per object."""
        match = _OBJECT_ID_RE.search(path)
        if match:
            return f"{match.group(1)}-{match.group(2)}"
        # Without them, keep the path, unless it would make the alert buttons' custom_id too long.
        if len(path) <= 60:
            return path
        return "h" + hashlib.sha1(path.encode("utf-8")).hexdigest()[:16]

    def parse_page(self, soup: BeautifulSoup) -> list[Listing]:
        # A city without listings still renders the (empty) list; a page without it changed layout.
        if soup.select_one(".pandlist") is None:
            raise ValueError(f"{self.source_name}: listing container not found; the page layout changed")
        listings = []
        for card in soup.select(".pandlist-container"):
            listing = self.parse_card(card)
            if listing is not None:
                listings.append(listing)
        return listings

    def parse_card(self, card: Tag) -> Listing | None:
        link = card.select_one("a[href]")
        href = link["href"] if link else ""
        match = _PATH_RE.search(href)
        if not match:  # sale objects live under /koop/
            return None
        path = match.group(1)
        listing_id = self.listing_id(path)

        specs: dict[str, str] = {}
        for item in card.select(".pand-specs li"):
            cells = item.find_all("span", recursive=False)
            if len(cells) >= 2:
                specs[self._text(cells[0]).lower()] = self._text(cells[1])

        asset_type = specs.get("type", "")
        path_type = path.split("/")[1] if path.count("/") >= 1 else ""
        if any(word in f"{asset_type} {path_type}".lower() for word in _SKIP_WORDS):
            return None

        price_text = self._text(card.select_one(".pand-price"))
        if _SALE_PRICE_RE.search(price_text.lower()):
            return None
        rent = self.parse_price(price_text) if "€" in price_text or "p/mnd" in price_text.lower() else None

        title_node = card.select_one(".pand-title")
        address_node = title_node.select_one(".pand-address") if title_node else None
        street = self._text(address_node)
        city = ""
        if title_node is not None:
            city = (title_node.find(string=True, recursive=False) or "").strip().rstrip(",").strip()

        area_match = _AREA_RE.search(specs.get("woonoppervlakte", ""))
        available_text = specs.get("beschikbaarheid", "")
        available_from = None
        if _DATE_RE.fullmatch(available_text):
            parsed = self.parse_available_from(available_text)
            available_from = parsed if parsed and _ISO_RE.fullmatch(parsed) else None

        status = self._text(card.select_one(".pand-status"))
        unavailable = any(word in status.lower() for word in _UNAVAILABLE_WORDS)

        raw_features = {"status": status, "type": asset_type}
        for label, key in (("interieur", "interior"), ("energielabel", "energy_label"), ("max. huurperiode", "rental_period")):
            if specs.get(label):
                raw_features[key] = specs[label]

        return Listing(
            source_site=self.source_name,
            source_listing_id=listing_id,
            source_url=self.absolute_url(href),
            title=street or f"{self.source_name} listing {listing_id}",
            city=city or None,
            rent_price=rent,
            living_area_m2=int(area_match.group(1)) if area_match else None,
            rooms_total=None,
            bedrooms=self.parse_int(specs.get("slaapkamers")),
            available_from=available_from,
            raw_features=raw_features,
            is_available=False if unavailable else self.map_status_to_available(status or None, default=True),
            listing_status=status.lower() or "te huur",
        )
