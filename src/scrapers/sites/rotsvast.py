from __future__ import annotations

import logging
import re

import httpx
from bs4 import BeautifulSoup, Tag

from src.models.listing import Listing
from src.scrapers.base import BaseScraper


logger = logging.getLogger(__name__)

_ID_RE = re.compile(r"/huren/([^/]+)/?$")
_HUUR_ID_RE = re.compile(r"-(h\d+)$")
_AREA_RE = re.compile(r"(\d+)\s*m")
_ISO_RE = re.compile(r"\d{4}-\d{2}-\d{2}")
_SALE_PRICE_RE = re.compile(r"(?<![a-z])(?:k\.k\.|v\.o\.n\.)")
_SKIP_WORDS = ("parkeer", "garage", "berging")
_UNAVAILABLE_WORDS = ("verhuurd", "gereserveerd", "optie")


class RotsvastScraper(BaseScraper):
    """Rotsvast's national rental overview (/huren/): server-rendered cards, 10 per page.

    /wonen/ is the sale list and is never read. The list is not newest-first: promoted cards
    ("Topwoning", "Tophuis", "Topper") lead it and "Nieuw" ones follow from about page 3, so
    every run reads all `max_pages` and never stops on a page of known listings. Any query
    string (`?search=`, `?department=`) and deeper uncached pages answer 503 with a JavaScript
    cookie guard (recon 2026-12-31). The scraper does not pass that guard: a 503 or 404 after
    the first page ends the read, without retries.
    """

    source_name = "rotsvast"
    base_url = "https://www.rotsvast.nl"
    max_pages = 3
    # Deeper pages sit behind a JavaScript cookie guard (503) that the scraper does not
    # pass, so full reads stay at max_pages too.
    full_read_max_pages = None
    # Not newest-first, so it never stops early; the flag makes the runner pass full_read
    # and touch the listings on pages a normal run does not reach.
    stops_early = True

    def search(self, max_retries: int = 2) -> list[Listing]:
        unique: dict[str, Listing] = {}
        for page in range(1, self.page_limit() + 1):
            path = "/huren/" if page == 1 else f"/huren/page/{page}/"
            try:
                # A 503 after page 1 is the site's guard page; retrying only hits it again.
                soup = self.fetch_soup(path, max_retries=max_retries if page == 1 else 0)
            except httpx.HTTPStatusError as exc:
                status = exc.response.status_code
                if page == 1 or status not in (404, 503):
                    raise
                logger.info("Rotsvast: page %d answered %d, reading stops there", page, status)
                break
            cards = self.page_cards(soup)
            for card in cards:
                listing = self.parse_card(card)
                if listing is not None:
                    unique.setdefault(listing.source_listing_id, listing)
            if not cards:  # raw cards: a page of only skipped objects does not end the list
                break
        self.partial = not self.full_read
        return list(unique.values())

    def page_cards(self, soup: BeautifulSoup) -> list[Tag]:
        container = soup.select_one(".house-list__overview__items")
        if container is None:
            raise ValueError("Rotsvast: listing container not found; the page layout changed")
        return container.select("a.card--house")

    def parse_page(self, soup: BeautifulSoup) -> list[Listing]:
        listings = []
        for card in self.page_cards(soup):
            listing = self.parse_card(card)
            if listing is not None:
                listings.append(listing)
        return listings

    def parse_card(self, card: Tag) -> Listing | None:
        href = card.get("href", "")
        match = _ID_RE.search(href)
        # Sale objects live under /wonen/; the map template card holds "{{ url }}".
        if not match or "{{" in href:
            return None
        slug = match.group(1)
        id_match = _HUUR_ID_RE.search(slug)
        listing_id = id_match.group(1) if id_match else slug

        texts = [self._text(node) for node in card.select(".card-house__text")]
        city = texts[0] if texts else ""
        price_text = texts[-1] if len(texts) > 1 else ""
        title = self._text(card.select_one(".card-house__title"))

        lowered = f"{slug} {title}".lower()
        if any(word in lowered for word in _SKIP_WORDS):
            return None
        # A sale price ("k.k.", "v.o.n.") on a rental path is still not a rent.
        if _SALE_PRICE_RE.search(price_text.lower()):
            return None

        area = bedrooms = None
        availability = ""
        for item in card.select(".card-house__list li"):
            text = self._text(item)
            if item.select_one(".icon-surface"):
                area_match = _AREA_RE.search(text)
                area = int(area_match.group(1)) if area_match else None
            elif item.select_one(".icon-bed"):
                bedrooms = self.parse_int(text)
            elif item.select_one(".icon-clock"):
                availability = text

        label = self._text(card.select_one(".card-house__label .label"))
        unavailable = any(word in label.lower() for word in _UNAVAILABLE_WORDS)
        rent = self.parse_price(price_text) if "p.m" in price_text.lower() or "€" in price_text else None
        parsed_date = self.parse_available_from(availability)
        available_from = parsed_date if parsed_date and _ISO_RE.fullmatch(parsed_date) else None

        return Listing(
            source_site=self.source_name,
            source_listing_id=listing_id,
            source_url=self.absolute_url(href),
            title=title or f"Rotsvast listing {listing_id}",
            city=city or None,
            rent_price=rent,
            living_area_m2=area,
            rooms_total=None,
            bedrooms=bedrooms,
            available_from=available_from,
            raw_features={"label": label, "availability": availability},
            is_available=False if unavailable else self.map_status_to_available(label or None, default=True),
            listing_status=label.lower() or "te huur",
        )
