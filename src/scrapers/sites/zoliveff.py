from __future__ import annotations

import logging
import re

import httpx
from bs4 import BeautifulSoup, Tag

from src.filtering.municipalities import get_municipality
from src.models.listing import Listing
from src.scrapers.base import BaseScraper
from src.scrapers.sites.mvgm import MvgmScraper


logger = logging.getLogger(__name__)

_PATH_RE = re.compile(r"/huur/(.+?)/?$")
_AREA_RE = re.compile(r"(\d+)\s*m")
_DATE_RE = re.compile(r"\d{1,2}-\d{1,2}-\d{4}")
_ISO_RE = re.compile(r"\d{4}-\d{2}-\d{2}")
_SALE_PRICE_RE = re.compile(r"(?<![a-z])(?:k\.k\.|v\.o\.n\.)")
_SKIP_WORDS = ("parkeer", "garage", "berging")
_UNAVAILABLE_WORDS = ("verhuurd", "gereserveerd", "optie", "onder bod")


class ZoLiveFFScraper(BaseScraper):
    """Sites built on the "ZoLiveFF" CMS (123Wonen, Expat Rentals): server-rendered city pages.

    A city page (`city_path`) holds `.pandlist-container` cards, so the listings are in the HTML
    itself; the `assets/json/.../objects` URL the page references only fills the filter sidebar.
    One page per city in the search scope, no paging.
    """

    city_path = "/huurwoningen/in/{slug}"
    default_slug = "den-haag"
    max_cities = 5
    # Municipality key -> the site's slug, where the main place does not work as one.
    slug_overrides: dict[str, str] = {}

    def city_slugs(self) -> list[str]:
        slugs: set[str] = set()
        for key in self.scope.municipalities:
            if key in self.slug_overrides:
                slugs.add(self.slug_overrides[key])
                continue
            municipality = get_municipality(key)
            if municipality is None:
                continue
            slug = re.sub(r"[^a-z0-9]+", "-", municipality.main_place.lower().replace("'", "")).strip("-")
            if slug:
                slugs.add(slug)
        ordered = sorted(slugs)
        if len(ordered) > self.max_cities:
            logger.info("%s: scope has %d cities, reading only %s", self.source_name, len(ordered), ordered[: self.max_cities])
        return ordered[: self.max_cities] or [self.default_slug]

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
        # Every city 404ing means the URL scheme changed, not that one slug is wrong.
        if missing and len(missing) == len(slugs):
            raise ValueError(f"{self.source_name}: every city page returned 404 ({', '.join(missing)})")
        return list(unique.values())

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
            parsed = MvgmScraper.parse_available_from(available_text)
            available_from = parsed if parsed and _ISO_RE.fullmatch(parsed) else None

        status = self._text(card.select_one(".pand-status"))
        unavailable = any(word in status.lower() for word in _UNAVAILABLE_WORDS)

        raw_features = {"status": status, "type": asset_type}
        for label, key in (("interieur", "interior"), ("energielabel", "energy_label"), ("max. huurperiode", "rental_period")):
            if specs.get(label):
                raw_features[key] = specs[label]

        return Listing(
            source_site=self.source_name,
            source_listing_id=path,
            source_url=self.absolute_url(href),
            title=street or f"{self.source_name} listing {path}",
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
