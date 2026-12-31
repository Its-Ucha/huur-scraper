from __future__ import annotations

import re

from src.scrapers.base import BaseScraper


# BPD Woningfonds and Ikwilhuren both run on MVGM's rental platform: server-rendered
# overview pages with /object/<id>/ detail links. Only the card markup differs.

UNAVAILABLE_STATUS_WORDS = ("verhuurd", "gereserveerd", "optie")
_OBJECT_ID_RE = re.compile(r"/object/(?:.*-)?([0-9a-f]{32})/?$")


class MvgmScraper(BaseScraper):
    @staticmethod
    def object_id(href: str) -> str | None:
        match = _OBJECT_ID_RE.search(href)
        return match.group(1) if match else None

    @staticmethod
    def split_address(address: str) -> tuple[str, str]:
        match = re.match(r"^(.*?)\s+(\d.*)$", address.strip())
        return (match.group(1), match.group(2)) if match else (address.strip(), "")

    def is_available_status(self, status: str) -> bool:
        lowered = status.lower()
        if any(word in lowered for word in UNAVAILABLE_STATUS_WORDS):
            return False
        return self.map_status_to_available(status, default=True)
