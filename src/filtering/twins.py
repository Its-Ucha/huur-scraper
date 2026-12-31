from __future__ import annotations

import re
import unicodedata
from functools import lru_cache

from src.filtering.municipalities import get_municipality, municipality_for_place
from src.models.listing import Listing


POSTCODE = re.compile(r"\s*\b\d{4}\s?[A-Za-z]{2}\b")
HOUSE_NUMBER = re.compile(r"\s(\d+)")
# Letters glued to the number (228A, 166IA, 12hs), then an optional unit token (9 81, 12-3, 104 H).
ATTACHED_LETTERS = re.compile(r"([a-z]{1,2})(?![a-z])")
UNIT_TOKEN = re.compile(r"[\s\-/]+([a-z0-9]{1,3})(?![a-z0-9])")


def _fold(value: str) -> str:
    decomposed = unicodedata.normalize("NFKD", value.lower())
    return "".join(char for char in decomposed if not unicodedata.combining(char))


def _letters(value: str) -> str:
    return "".join(char for char in _fold(value) if char.isalnum())


@lru_cache(maxsize=256)
def _city_words(city: str | None) -> tuple[str, ...]:
    words = {_fold(city).strip()} if city else set()
    key = municipality_for_place(city)
    municipality = get_municipality(key) if key else None
    if municipality is not None:
        words.update(_fold(word).strip() for word in (municipality.name, *municipality.places))
    return tuple(sorted((word for word in words if word), key=len, reverse=True))


def _strip_city(text: str, city: str | None) -> str:
    for word in _city_words(city):
        stripped = re.sub(rf"[\s,\-]*(?<![a-z0-9]){re.escape(word)}\s*$", "", text)
        if stripped != text:
            return stripped
    return text


@lru_cache(maxsize=4096)
def address_parts(title: str, city: str | None = None) -> tuple[str, str | None, str | None]:
    """Normalised street, house number and addition (unit or letter) of a listing title.

    Sources title the same home differently: "Zwolsestraat 352", "Dedemsvaartweg",
    "Jacob Gillesstraat 2582XW Den Haag", "Prinses Beatrixlaan 9 81" (house + unit).
    """
    text = _fold(title or "")
    postcode = POSTCODE.search(text)
    if postcode is not None:
        text = text[: postcode.start()]
    text = _strip_city(text.strip(), city)
    number = HOUSE_NUMBER.search(text)
    if number is None:
        return _letters(text), None, None
    street = _letters(text[: number.start()])
    rest = text[number.end() :]
    addition = ""
    attached = ATTACHED_LETTERS.match(rest)
    if attached is not None:
        addition = attached.group(1)
        rest = rest[attached.end() :]
    unit = UNIT_TOKEN.match(rest)
    if unit is not None:
        addition += unit.group(1)
    return street, number.group(1), addition or None


def street_and_number(title: str) -> tuple[str, str | None]:
    street, number, _ = address_parts(title)
    return street, number


@lru_cache(maxsize=256)
def _municipality(city: str | None) -> str | None:
    return municipality_for_place(city)


def same_home(a: Listing, b: Listing) -> bool:
    """True when two adverts from different sources are almost certainly the same home."""
    if a.source_site == b.source_site:
        return False
    municipality = _municipality(a.city)
    if municipality is None or municipality != _municipality(b.city):
        return False
    street_a, number_a, addition_a = address_parts(a.title, a.city)
    street_b, number_b, addition_b = address_parts(b.title, b.city)
    if not street_a or street_a != street_b:
        return False
    if number_a is not None and number_b is not None and number_a != number_b:
        return False
    if addition_a is not None and addition_b is not None and addition_a != addition_b:
        return False
    if a.rent_price is None or b.rent_price is None:
        return False
    if abs(a.rent_price - b.rent_price) > 0.05 * max(a.rent_price, b.rent_price):
        return False
    if a.living_area_m2 is None or b.living_area_m2 is None:
        return False
    biggest = max(a.living_area_m2, b.living_area_m2)
    return abs(a.living_area_m2 - b.living_area_m2) <= max(3, 0.05 * biggest)
