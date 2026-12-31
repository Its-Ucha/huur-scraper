from __future__ import annotations

from src.scrapers.sites.zoliveff import ZoLiveFFScraper


class Wonen123Scraper(ZoLiveFFScraper):
    """123Wonen's city pages (/huurwoningen/in/<city>); see ZoLiveFFScraper."""

    source_name = "123wonen"
    base_url = "https://www.123wonen.nl"
    # From recon 2026-12-31: Den Haag's listings are stored as "Den Haag ('s-Gravenhage)",
    # which "s-gravenhage" finds and "den-haag" does not. Two-place municipalities read
    # both places, as the search only matches one city name.
    slug_overrides = {
        "den-haag": ("s-gravenhage",),
        "leidschendam-voorburg": ("leidschendam", "voorburg"),
        "pijnacker-nootdorp": ("pijnacker", "nootdorp"),
    }
