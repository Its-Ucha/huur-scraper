from __future__ import annotations

import re

from src.filtering.municipalities import municipality_for_place
from src.models.listing import Listing


POSTCODE = re.compile(r"\s*\b\d{4}\s?[A-Za-z]{2}\b")
HOUSE_NUMBER = re.compile(r"\s(\d+)(?=[\s\-/]|[A-Za-z]?\b)")


def _letters(value: str) -> str:
    return "".join(char for char in value.lower() if char.isalnum())


def street_and_number(title: str) -> tuple[str, str | None]:
    """Normalised street and house number (None when the title has none).

    Sources title the same home differently: "Zwolsestraat 352", "Dedemsvaartweg",
    "Jacob Gillesstraat 2582XW Den Haag", "Prinses Beatrixlaan 9 81" (house + unit).
    """
    text = title or ""
    postcode = POSTCODE.search(text)
    if postcode is not None:
        text = text[: postcode.start()]
    number = HOUSE_NUMBER.search(text)
    if number is None:
        return _letters(text), None
    return _letters(text[: number.start()]), number.group(1)


def same_home(a: Listing, b: Listing) -> bool:
    """True when two adverts from different sources are almost certainly the same home."""
    if a.source_site == b.source_site:
        return False
    municipality = municipality_for_place(a.city)
    if municipality is None or municipality != municipality_for_place(b.city):
        return False
    street_a, number_a = street_and_number(a.title)
    street_b, number_b = street_and_number(b.title)
    if not street_a or street_a != street_b:
        return False
    if number_a is not None and number_b is not None and number_a != number_b:
        return False
    if a.rent_price is None or b.rent_price is None:
        return False
    if abs(a.rent_price - b.rent_price) > 0.05 * max(a.rent_price, b.rent_price):
        return False
    if a.living_area_m2 is None or b.living_area_m2 is None:
        return False
    biggest = max(a.living_area_m2, b.living_area_m2)
    return abs(a.living_area_m2 - b.living_area_m2) <= max(3, 0.05 * biggest)
