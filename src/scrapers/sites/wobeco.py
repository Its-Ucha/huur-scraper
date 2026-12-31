from __future__ import annotations

import logging
from urllib.parse import quote

from src.models.listing import Listing
from src.scrapers.base import BaseScraper

logger = logging.getLogger(__name__)


class WobecoScraper(BaseScraper):
    source_name = "wobeco"
    base_url = "https://www.wobeco.com/rts/collections/public/c90a4b31/runtime/collection/EAZLEE/query-data"
    query = (
        "(filters:!((field:division,operator:eq,value:property),"
        "(field:tmp_label,operator:NIN,value:!('*')),"
        "(field:tmp_forrent,operator:EQ,value:'1'),"
        "(field:po-api,operator:NE,value:'*')),"
        "sortBy:!((direction:asc,field:ranking)))"
    )
    page_size = 100
    max_pages = 5
    non_home_types = {"Parkeergelegenheid", "Garage", "Berging"}

    def query_url(self, page: int) -> str:
        return (
            f"{self.base_url}?pageSize={self.page_size}&pageNumber={page}"
            f"&query={quote(self.query, safe='')}&language=DUTCH"
        )

    def search(self, max_retries: int = 2) -> list[Listing]:
        listings: list[Listing] = []
        total_pages = 1
        page = 0
        while page < min(total_pages, self.max_pages):
            payload = self.fetch_json(self.query_url(page), max_retries=max_retries)
            values = payload.get("values")
            if not isinstance(values, list):
                raise ValueError(f"Wobeco page {page} has no list of values")
            for item in values:
                listing = self.parse_item(item)
                if listing is not None:
                    listings.append(listing)
            if page == 0:
                pages = (payload.get("page") or {}).get("totalPages")
                if pages is None:
                    total_pages = 1
                elif isinstance(pages, int) and not isinstance(pages, bool) and pages > 0:
                    total_pages = pages
                else:
                    raise ValueError(f"Wobeco returned invalid totalPages: {pages!r}")
                if total_pages > self.max_pages:
                    logger.warning(
                        "Wobeco has %d pages, reading only the first %d", total_pages, self.max_pages
                    )
            page += 1

        unique: dict[str, Listing] = {item.source_listing_id: item for item in listings}
        return list(unique.values())

    def parse_item(self, item: dict) -> Listing | None:
        item = item.get("data") if isinstance(item, dict) else None
        if not isinstance(item, dict):
            return None

        listing_id_raw = item.get("id")
        if listing_id_raw is None:
            return None

        asset_type = item.get("property_type_1")
        if isinstance(asset_type, str) and (
            asset_type in self.non_home_types or "parkeer" in asset_type.lower()
        ):
            return None

        listing_id = str(listing_id_raw)
        url = "https://www.wobeco.com/woning/" + item.get("page_item_url", "")

        title = item.get("street-zip-city") or f"Wobeco listing {listing_id}"
        city = item.get("city")
        city = city.strip() if isinstance(city, str) else None

        status = item.get("forrent")
        listing_status = "available" if status else "unavailable"
        is_available = self.map_status_to_available(status, default=False)


        available_from = None

        raw_features = {
            "status": status if isinstance(status, str) else "",
            "postal_code": str(item.get("locality", {}).get("zipcode", "")),
            "street": str(item.get("locality", {}).get("street", "")),
            "house_number": f"{item.get('locality', {}).get('number', '')}{item.get('locality', {}).get('addition', '')}",
            "asset_type": str(item.get("property_type_1") or ""),
            "furniture": str(item.get("interior") or ""),
        }

        rent_price = item.get("price")
        if not isinstance(rent_price, int):
            rent_price = self.parse_int(str(rent_price) if rent_price is not None else None)

        living_area = item.get("surface")
        if not isinstance(living_area, int):
            living_area = self.parse_int(str(living_area) if living_area is not None else None)

        total_rooms = item.get("counts", {}).get("total_rooms")
        if not isinstance(total_rooms, int):
            total_rooms = self.parse_int(str(total_rooms) if total_rooms is not None else None)

        bedrooms = item.get("num_bedrooms")
        if not isinstance(bedrooms, int):
            bedrooms = self.parse_int(str(bedrooms) if bedrooms is not None else None)

        return Listing(
            source_site=self.source_name,
            source_listing_id=listing_id,
            source_url=url,
            title=title,
            city=city,
            rent_price=rent_price,
            living_area_m2=living_area,
            rooms_total=total_rooms,
            bedrooms=bedrooms,
            available_from=available_from,
            raw_features=raw_features,
            is_available=is_available,
            listing_status=listing_status,
        )
