from __future__ import annotations

import re

from bs4 import BeautifulSoup, Tag

from src.models.listing import Listing
from src.scrapers.base import BaseScraper


_ID_RE = re.compile(r"/huren/([^/]+)/?$")
_HUUR_ID_RE = re.compile(r"-(h\d+)$")
_AREA_RE = re.compile(r"(\d+)\s*m")
_SKIP_WORDS = ("parkeer", "garage", "berging")
_UNAVAILABLE_WORDS = ("verhuurd", "gereserveerd", "optie")


class RotsvastScraper(BaseScraper):
    """Rotsvast's rental overview (/huren/): server-rendered cards, newest pages first.

    /wonen/ is the sale list and is never read. The site's `?search=` filter answered 503
    to the scraper (recon 2026-12-31), so the scraper reads the national list's newest pages.
    """

    source_name = "rotsvast"
    base_url = "https://www.rotsvast.nl"
    max_pages = 3
    stops_early = True

    def search(self, max_retries: int = 2) -> list[Listing]:
        self.partial = False
        unique: dict[str, Listing] = {}
        for page in range(1, self.max_pages + 1):
            path = "/huren/" if page == 1 else f"/huren/page/{page}/"
            soup = self.fetch_soup(path, max_retries=max_retries)
            listings = self.parse_page(soup)
            for listing in listings:
                unique.setdefault(listing.source_listing_id, listing)
            if not listings:
                break
            if not self.full_read and all(item.source_listing_id in self.known_ids for item in listings):
                self.partial = True
                break
        return list(unique.values())

    def parse_page(self, soup: BeautifulSoup) -> list[Listing]:
        container = soup.select_one(".house-list__overview__items")
        if container is None:
            raise ValueError("Rotsvast: listing container not found; the page layout changed")
        listings = []
        for card in container.select("a.card--house"):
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
        if re.search(r"k\.?k\.?|v\.?o\.?n\.?", price_text.lower()):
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
            available_from=None,
            raw_features={"label": label, "availability": availability},
            is_available=False if unavailable else self.map_status_to_available(label or None, default=True),
            listing_status=label.lower() or "te huur",
        )
