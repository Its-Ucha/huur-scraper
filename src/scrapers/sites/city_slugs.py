from __future__ import annotations

import logging
import re
import time

from src.filtering.municipalities import get_municipality


logger = logging.getLogger(__name__)


class CitySlugMixin:
    """City slugs for the sites that list per city (123Wonen, Vastgoed Nederland).

    The slugs come from the search scope's municipalities (the main place of each, or
    `slug_overrides`); an empty scope reads `default_slug`. More than `max_cities` slugs are
    read in turns, so every city is read regularly.
    """

    default_slug = "s-gravenhage"
    max_cities = 5
    # The scope is read in turns: the window advances every `rotate_minutes`.
    rotate_minutes = 20
    clock = staticmethod(time.time)
    # Municipality key -> the site's slugs, where the main place alone does not find its listings.
    slug_overrides: dict[str, tuple[str, ...]] = {}

    @staticmethod
    def place_slug(place: str) -> str:
        # "Rijswijk (ZH)" -> "rijswijk", "'s-Gravenhage" -> "s-gravenhage".
        name = re.sub(r"\s*\(.*?\)\s*", " ", place).strip().lower().replace("'", "")
        return re.sub(r"[^a-z0-9]+", "-", name).strip("-")

    def city_slugs(self, rotate: bool = True) -> list[str]:
        """The slugs to read. `rotate=False` returns all of them, sorted, without the cap."""
        slugs: set[str] = set()
        for key in self.scope.municipalities:
            if key in self.slug_overrides:
                slugs.update(self.slug_overrides[key])
                continue
            municipality = get_municipality(key)
            if municipality is None:
                continue
            slug = self.place_slug(municipality.main_place)
            if slug:
                slugs.add(slug)
        ordered = sorted(slugs)
        if not ordered:
            return [self.default_slug]
        if not rotate or len(ordered) <= self.max_cities:
            return ordered
        # More cities than one run may read: take turns, so every city is read regularly.
        offset = (int(self.clock() // 60) // self.rotate_minutes) % len(ordered)
        chosen = (ordered[offset:] + ordered[:offset])[: self.max_cities]
        logger.info("%s: scope has %d cities, reading %s this run", self.source_name, len(ordered), chosen)
        return chosen
