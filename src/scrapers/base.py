from __future__ import annotations

import datetime as dt
import logging
import random
import re
import time
from typing import Any

import httpx
from bs4 import BeautifulSoup, Tag

from src.config import Settings
from src.models.listing import Listing
from src.scrapers.blocks import parse_retry_after
from src.scrapers.scope import SearchScope


_BLOCK_STATUSES = {403, 429}
DUTCH_MONTHS = {
    "januari": 1,
    "februari": 2,
    "maart": 3,
    "april": 4,
    "mei": 5,
    "juni": 6,
    "juli": 7,
    "augustus": 8,
    "september": 9,
    "oktober": 10,
    "november": 11,
    "december": 12,
}
_TRANSPORT_RETRY_WAIT = 15
logger = logging.getLogger(__name__)


class SourceBlockedError(Exception):
    def __init__(self, message: str, status_code: int, retry_after: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.retry_after = retry_after


class NotModifiedError(Exception):
    """The site answered 304 to a conditional request: nothing changed since the last read."""


class BaseScraper:
    source_name: str = "base"
    # Prefix for relative paths in fetch_soup/absolute_url; HTML scrapers set it.
    base_url: str = ""
    # url -> {"etag": ..., "last_modified": ...}. None turns conditional requests off;
    # the runner sets a dict for sources with `conditional: true`.
    validators: dict[str, dict[str, str]] | None = None
    # Paged scrapers that may stop once a page has nothing new set this. The runner
    # then fills known_ids/full_read before search(); the scraper sets partial.
    stops_early: bool = False
    known_ids: frozenset[str] = frozenset()
    full_read: bool = True
    partial: bool = False
    # Pages a paged scraper reads per run, and how deep the 6-hourly full read may go.
    max_pages: int = 1
    full_read_max_pages: int | None = None

    def __init__(self, settings: Settings, scope: SearchScope | None = None) -> None:
        self.settings = settings
        self.scope = scope or SearchScope()

    def search(self) -> list[Listing]:
        raise NotImplementedError

    def page_limit(self) -> int:
        if self.full_read:
            return max(self.full_read_max_pages or 0, self.max_pages)
        return self.max_pages

    def default_headers(self, headers: dict[str, str] | None = None) -> dict[str, str]:
        merged = {
            "User-Agent": self.settings.user_agent,
            "Accept": "*/*",
        }
        if headers:
            merged.update(headers)
        return merged

    def request_with_backoff(
        self,
        method: str,
        url: str,
        *,
        max_retries: int = 2,
        headers: dict[str, str] | None = None,
        params: dict[str, Any] | None = None,
        json_payload: Any | None = None,
        form_data: dict[str, Any] | None = None,
    ) -> httpx.Response:
        request_headers = self.default_headers(headers)
        timeout = self.settings.request_timeout_seconds
        base_wait = 2
        normalized_method = method.upper()
        validator_key: str | None = None
        if self.validators is not None and normalized_method == "GET" and json_payload is None:
            validator_key = str(httpx.URL(url).copy_merge_params(params or {}))
            known = self.validators.get(validator_key, {})
            if known.get("etag"):
                request_headers["If-None-Match"] = known["etag"]
            if known.get("last_modified"):
                request_headers["If-Modified-Since"] = known["last_modified"]

        for attempt in range(max_retries + 1):
            self.jitter_sleep(0.8, 1.8)
            logger.info(
                "Request source=%s method=%s url=%s attempt=%d/%d",
                self.source_name,
                normalized_method,
                url,
                attempt + 1,
                max_retries + 1,
            )

            try:
                response = httpx.request(
                    method=normalized_method,
                    url=url,
                    headers=request_headers,
                    params=params,
                    json=json_payload,
                    data=form_data,
                    timeout=timeout,
                    follow_redirects=True,
                )
            except httpx.TransportError as exc:
                # Timeouts and dropped connections are usually short slow spells on the site.
                if attempt >= max_retries:
                    raise
                wait_seconds = _TRANSPORT_RETRY_WAIT * (attempt + 1)
                logger.warning(
                    "Transport error source=%s method=%s error=%s; retrying in %ss",
                    self.source_name,
                    normalized_method,
                    exc,
                    wait_seconds,
                )
                time.sleep(wait_seconds)
                continue
            logger.info(
                "Response source=%s method=%s status=%s url=%s",
                self.source_name,
                normalized_method,
                response.status_code,
                url,
            )

            if response.status_code in _BLOCK_STATUSES:
                # Never retried: hammering a site that said no only gets us blocked for longer.
                retry_after = parse_retry_after(
                    response.headers.get("Retry-After"), dt.datetime.now(dt.timezone.utc)
                )
                raise SourceBlockedError(
                    f"Blocked with status {response.status_code} for {self.source_name}",
                    response.status_code,
                    retry_after,
                )

            if validator_key is not None and response.status_code == 304:
                raise NotModifiedError(f"Not modified: {self.source_name}")

            if response.status_code >= 500 and attempt < max_retries:
                wait_seconds = base_wait * (attempt + 1)
                logger.warning(
                    "Server error source=%s method=%s status=%s; retrying in %ss",
                    self.source_name,
                    normalized_method,
                    response.status_code,
                    wait_seconds,
                )
                time.sleep(wait_seconds)
                continue

            if validator_key is not None and 200 <= response.status_code < 300:
                stored = {
                    field: response.headers[header]
                    for field, header in (("etag", "ETag"), ("last_modified", "Last-Modified"))
                    if response.headers.get(header)
                }
                if stored:
                    self.validators[validator_key] = stored

            return response

        raise RuntimeError(f"Failed to request {url}")

    def fetch_json(
        self,
        url: str,
        *,
        max_retries: int = 2,
        headers: dict[str, str] | None = None,
        params: dict[str, Any] | None = None,
        method: str = "GET",
        json_payload: Any | None = None,
        form_data: dict[str, Any] | None = None,
    ) -> Any:
        merged_headers = self.default_headers(headers)
        merged_headers.setdefault("Accept", "application/json")

        response = self.request_with_backoff(
            method=method,
            url=url,
            max_retries=max_retries,
            headers=merged_headers,
            params=params,
            json_payload=json_payload,
            form_data=form_data,
        )
        response.raise_for_status()
        return response.json()

    def fetch_soup(
        self, path_or_url: str, *, max_retries: int, params: dict | None = None
    ) -> BeautifulSoup:
        url = path_or_url if path_or_url.startswith("http") else f"{self.base_url}{path_or_url}"
        response = self.request_with_backoff(
            "GET",
            url,
            max_retries=max_retries,
            headers={"Accept": "text/html"},
            params=params,
        )
        response.raise_for_status()
        return BeautifulSoup(response.text, "html.parser")

    def absolute_url(self, href: str) -> str:
        if href.startswith("//"):
            return f"https:{href}"
        if href.startswith("/"):
            return f"{self.base_url}{href}"
        return href

    @staticmethod
    def _text(node: Tag | None) -> str:
        return node.get_text(" ", strip=True) if node else ""

    @staticmethod
    def parse_price(text: str | None) -> int | None:
        # "987,-", "€ 1.300,- /mnd": dots are thousands separators, cents come after the comma.
        match = re.search(r"\d[\d.]*", text or "")
        return int(match.group(0).replace(".", "")) if match else None

    @staticmethod
    def parse_available_from(text: str | None) -> str | None:
        """'Beschikbaar vanaf 1 november 2026' / '01-11-2026' -> ISO date; other text kept as-is."""
        cleaned = re.sub(r"(?i)^beschikbaar vanaf\s*", "", (text or "").strip())
        if not cleaned:
            return None
        numeric = re.fullmatch(r"(\d{1,2})-(\d{1,2})-(\d{4})", cleaned)
        written = re.fullmatch(r"(\d{1,2})\s+([a-z]+)\s+(\d{4})", cleaned.lower())
        try:
            if numeric:
                day, month, year = (int(part) for part in numeric.groups())
                return dt.date(year, month, day).isoformat()
            if written and written.group(2) in DUTCH_MONTHS:
                day, year = int(written.group(1)), int(written.group(3))
                return dt.date(year, DUTCH_MONTHS[written.group(2)], day).isoformat()
        except ValueError:
            pass
        return cleaned

    @staticmethod
    def jitter_sleep(min_seconds: float, max_seconds: float) -> None:
        time.sleep(random.uniform(min_seconds, max_seconds))

    @staticmethod
    def parse_int(value: str | None) -> int | None:
        if not value:
            return None
        cleaned = re.sub(r"[^0-9]", "", value)
        if not cleaned:
            return None
        return int(cleaned)

    @staticmethod
    def map_status_to_available(status: object, default: bool = True) -> bool:
        if status is None:
            return default

        if isinstance(status, bool):
            return status

        if isinstance(status, (int, float)):
            return status > 0

        text = str(status).strip().lower()
        if not text:
            return default

        unavailable_tokens = {
            "unavailable",
            "not available",
            "rented",
            "verhuurd",
            "onder optie",
            "option",
            "sold",
            "inactive",
            "off market",
            "niet beschikbaar",
        }
        available_tokens = {
            "available",
            "te huur",
            "for rent",
            "actief",
            "active",
            "beschikbaar",
            "open",
            "1",
            "true",
            "yes",
        }

        if text in unavailable_tokens:
            return False
        if text in available_tokens:
            return True

        return default
