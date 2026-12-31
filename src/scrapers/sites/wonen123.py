from __future__ import annotations

from src.scrapers.sites.zoliveff import ZoLiveFFScraper


class Wonen123Scraper(ZoLiveFFScraper):
    """123Wonen's city pages (/huurwoningen/in/<city>); see ZoLiveFFScraper."""

    source_name = "123wonen"
    base_url = "https://www.123wonen.nl"
