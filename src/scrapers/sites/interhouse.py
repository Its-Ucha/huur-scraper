from __future__ import annotations

import logging
import math
import re

from bs4 import BeautifulSoup, Tag

from src.models.listing import Listing
from src.scrapers.base import BaseScraper


logger = logging.getLogger(__name__)


_PATH_RE = re.compile(r"/vastgoed/([^/]+)/(.+?)/?$")
_AREA_RE = re.compile(r"(\d+)\s*m\b")
_DATE_RE = re.compile(r"\d{1,2}-\d{1,2}-\d{4}")
_SALE_PRICE_RE = re.compile(r"(?<![a-z])(?:k\.k\.|v\.o\.n\.)")
_SKIP_WORDS = ("parkeer", "garage", "berging", "bog")
_UNAVAILABLE_WORDS = ("verhuurd", "gereserveerd", "optie", "onder bod")


class InterhouseScraper(BaseScraper):
    """Interhouse's rental search (/aanbod/?offer=huur), newest first.

    The page ships an empty results div; its own script fills it by POSTing
    action=building_results_action to admin-ajax.php with a query string (no nonce), and gets
    back an HTML fragment of cards. The scraper sends that same request. The only city filter
    is per office and could not be verified (recon 2026-12-31), so it reads the national
    list's newest pages.
    """

    source_name = "interhouse"
    base_url = "https://interhouse.nl"
    ajax_url = "https://interhouse.nl/wp-admin/admin-ajax.php"
    max_pages = 3
    full_read_max_pages = 12
    page_size = 18
    stops_early = True

    def search(self, max_retries: int = 2) -> list[Listing]:
        self.partial = False
        unique: dict[str, Listing] = {}
        limit = self.page_limit()
        page = 1
        while page <= limit:
            soup = self.fetch_results(page, max_retries=max_retries)
            listings = self.parse_page(soup)
            for listing in listings:
                unique.setdefault(listing.source_listing_id, listing)
            if page == 1:
                limit = self.pages_to_read(soup, limit)
            if not soup.select("a.c-result-item"):
                break
            if listings and not self.full_read and all(i.source_listing_id in self.known_ids for i in listings):
                self.partial = True
                break
            page += 1
        return list(unique.values())

    def pages_to_read(self, soup: BeautifulSoup, limit: int) -> int:
        """The list's own page count from the hidden total, capped at `limit`."""
        total = self.parse_int((soup.select_one("#totalResults") or {}).get("value"))
        if total is None:
            return limit
        pages = max(1, math.ceil(total / self.page_size))
        if pages > limit:
            logger.info("Interhouse: %d results (%d pages), read capped at %d pages", total, pages, limit)
        return min(pages, limit)

    def fetch_results(self, page: int, *, max_retries: int) -> BeautifulSoup:
        query = f"?offer=huur&number_of_results={self.page_size}&display=grid&paging={page}&language=nl_NL"
        response = self.request_with_backoff(
            "POST",
            self.ajax_url,
            max_retries=max_retries,
            headers={"Accept": "text/html"},
            form_data={"action": "building_results_action", "query": query},
        )
        response.raise_for_status()
        return BeautifulSoup(response.text, "html.parser")

    def parse_page(self, soup: BeautifulSoup) -> list[Listing]:
        cards = soup.select("a.c-result-item")
        # An empty search still returns the hidden total; a page with neither changed layout.
        if not cards and soup.select_one("#totalResults") is None:
            raise ValueError("Interhouse: result cards not found; the response layout changed")
        listings = []
        for card in cards:
            listing = self.parse_card(card)
            if listing is not None:
                listings.append(listing)
        return listings

    def parse_card(self, card: Tag) -> Listing | None:
        href = card.get("href", "")
        match = _PATH_RE.search(href)
        # Sale objects live under /vastgoed/koop/.
        if not match or match.group(1) != "huur":
            return None
        listing_id = match.group(2)

        asset_type = self._text(card.select_one(".c-result-item__title-type"))
        street = self._text(card.select_one(".c-result-item__title-address"))
        if any(word in asset_type.lower() for word in _SKIP_WORDS):
            return None

        price_text = self._text(card.select_one(".c-result-item__price-label"))
        # A sale price ("k.k.", "v.o.n.") on a rental path is still not a rent.
        if _SALE_PRICE_RE.search(price_text.lower()):
            return None
        rent = self.parse_price(price_text) if "p/mnd" in price_text.lower() or "\u20ac" in price_text else None

        status = self._text(card.select_one(".building-status"))
        area = None
        available_from = None
        for node in card.select(".c-result-item__data-value"):
            text = self._text(node)
            if area is None and node.select_one("sup") and (area_match := _AREA_RE.search(text)):
                area = int(area_match.group(1))
            elif _DATE_RE.fullmatch(text):
                available_from = self.parse_available_from(text)
        label = self._text(card.select_one(".c-result-item__image-label"))
        unavailable = any(word in f"{status} {label}".lower() for word in _UNAVAILABLE_WORDS)

        raw_features = {"status": status, "type": asset_type}
        # "Amsterdam - Zuid": the place, then the district.
        location = self._text(card.select_one(".c-result-item__location-label"))
        city, _, district = (part.strip() for part in location.partition(" - "))
        if district:
            raw_features["district"] = district
        notes = self._text(card.select_one(".c-result-item__price-notes"))
        if notes:
            raw_features["price_notes"] = notes

        return Listing(
            source_site=self.source_name,
            source_listing_id=listing_id,
            source_url=self.absolute_url(href),
            title=street or f"Interhouse listing {listing_id}",
            city=city or None,
            rent_price=rent,
            living_area_m2=area,
            rooms_total=None,
            bedrooms=None,
            available_from=available_from,
            raw_features=raw_features,
            is_available=False if unavailable else self.map_status_to_available(status or None, default=True),
            listing_status=status.lower() or "te huur",
        )
