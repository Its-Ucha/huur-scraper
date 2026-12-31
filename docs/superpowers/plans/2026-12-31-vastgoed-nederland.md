# Vastgoed Nederland Source Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add `vastgoed_nederland` as a polite `SCRAPE` source reading the newest-first city pages of vastgoednederland.nl for the profiles' area.

**Architecture:** Move 123Wonen's city-slug and rotation logic into a shared mixin, then build one card-parsing scraper on it with per-city newest-first paging in the `stops_early` pattern.

**Tech Stack:** Python 3.12, httpx, BeautifulSoup, unittest/pytest.

**Spec:** `docs/superpowers/specs/2026-12-31-vastgoed-nederland-design.md`

## Global Constraints

- No evasion: only the project User-Agent, no browser headers, no proxies, no challenge solving, no login, nothing robots.txt disallows (`/api/`, `/aanbod/zoeken`, `/*uitgebreid-zoeken`, `/*/zoeken/autocomplete*`, `/*/print`, login pages).
- Every request goes through `BaseScraper.fetch_soup` / `request_with_backoff`.
- Recon: at most 6 requests, sequential, at least 3 s apart, from a script in the session scratchpad (never committed). Saved default-sort pages already exist, use them for fixtures: `C:/Users/Ucha/AppData/Local/Temp/claude/s/210666286006/scratchpad/vn/{s-gravenhage,delft,zoetermeer}.html` (17, 13 and 4 cards; Zoetermeer has an "Onder optie" card; Den Haag shows links `?p=2`..`?p=5`).
- Terms: already read and accepted by the user for private use; do not re-check. The `sources.yaml` entry carries the comment: `# Disclaimer allows own, non-commercial use only: revisit (switch off or ask permission) before any paid or public use.`
- Policy entry: `mode: SCRAPE`, `min_interval_seconds: 1200`, `max_retries: 2`, `auto_disable_on_block: true`.
- Normalisation per CLAUDE.md: `rent_price` int euros or `None`; `bedrooms` stays `None` (the bed icon count goes to `raw_features["beds"]`); broker → `raw_features["broker"]`, energy label → `raw_features["energy_label"]`; availability from the card label; skip `parkeer`, `garage`, `berging` (case-insensitive, street/title text); skip sale prices (`k.k.`, `v.o.n.`).
- Missing listing grid and no results marker on a 200 page: `ValueError`. A city whose page says `0 huurwoningen gevonden`: `[]`.
- Tests: unittest style, fixtures under `tests/fixtures/vastgoed_nederland/` (trim to the results area: cards, pagination, the "N huurwoningen gevonden" text), scraper built with `Mock(spec=Settings)`, `fetch_soup` patched for paging.
- Live check: `./.venv/Scripts/python.exe -m src.main --once --sources vastgoed_nederland` exactly once, after the tests pass.

## Review Focus

1. "Onder optie", "Verhuurd", "Gereserveerd", "Onder bod" labels → `is_available=False`; "Nieuw" or no label → available.
2. A city page that ends before `max_pages` (Delft: 1 page) makes no request for page 2.
3. A full read reads every scope slug (no rotation) and all of a city's pages up to `full_read_max_pages`; reaching that cap with more pages left sets `partial = True`.
4. `'s-Gravenhage` as the card city resolves to the `den-haag` municipality through `municipality_for_place`.
5. A price "Prijs op aanvraag" or missing → `rent_price=None`, listing kept.

---

### Task 1: Shared city slugs and the Vastgoed Nederland scraper

**Files:**
- Create: `src/scrapers/sites/city_slugs.py`, `src/scrapers/sites/vastgoed_nederland.py`, `tests/test_vastgoed_nederland.py`, `tests/fixtures/vastgoed_nederland/*`
- Modify: `src/scrapers/sites/zoliveff.py`, `src/scrapers/factories.py`, `src/config/sources.yaml`, `CLAUDE.md`

**Interfaces:**
- Produces: `CitySlugMixin` in `city_slugs.py` with the attributes `default_slug = "s-gravenhage"`, `max_cities = 5`, `rotate_minutes = 20`, `clock = staticmethod(time.time)`, `slug_overrides: dict[str, tuple[str, ...]] = {}`, `place_slug(place: str) -> str` (static, moved unchanged) and `city_slugs(self, rotate: bool = True) -> list[str]`. With `rotate=False` it returns every slug, sorted, with no rotation and no `max_cities` cap. `ZoLiveFFScraper(CitySlugMixin, BaseScraper)` keeps its behaviour, so `tests/test_wonen123.py` passes unchanged.
- Produces: `VastgoedNederlandScraper(CitySlugMixin, BaseScraper)`, `source_name = "vastgoed_nederland"`, `base_url = "https://www.vastgoednederland.nl"`, `city_path = "/huurwoningen/{slug}"`, `sort_params = {"o": "datum_aanmelding", "d": "desc"}` (plus `"p": str(n)` for n ≥ 2), `stops_early = True`, `max_pages = 3`, `full_read_max_pages = 8`, `max_full_read_cities = 10`, `slug_overrides` from recon (start: `"den-haag": ("s-gravenhage",)`), `page_count(soup) -> int` (highest `p=` in the pagination links, else 1), `parse_page(soup) -> list[Listing]`, `parse_card(card: Tag) -> Listing | None`. ID: the digits of `woning-<digits>` in the card's href.

- [ ] **Step 1: Recon** (≤6 requests): one `/huurwoningen/s-gravenhage?o=datum_aanmelding&d=desc` page (confirm newest-first, same markup, and how its page links carry the sort), then the slugs `rijswijk`, `leidschendam`, `voorburg`, `pijnacker`, `nootdorp`. Record which slugs find their place's listings and what an unknown or empty slug returns; set `slug_overrides` from that. Save the sorted page as a fixture if its markup differs from the saved ones.
- [ ] **Step 2: Move the slug logic into `CitySlugMixin`.** Run `./.venv/Scripts/python.exe -m pytest tests/test_wonen123.py -q`. Expected: all pass, unchanged.
- [ ] **Step 3: Write failing tests** in `tests/test_vastgoed_nederland.py`:
  - `test_parses_den_haag_cards`: 17 listings; first one `source_listing_id == "684166"`, `rent_price == 2150`, `living_area_m2 == 103` (or the model's area field), city `"'s-Gravenhage"`, `raw_features["broker"] == "VERRA Makelaars"`, `raw_features["beds"] == "2"`, `bedrooms is None`, URL absolute.
  - `test_onder_optie_is_unavailable` (Zoetermeer fixture) and `test_nieuw_is_available`.
  - `test_price_on_request_kept_with_none`, `test_parking_and_sale_cards_skipped` (edit a copied card in the test).
  - `test_zero_results_page_returns_empty` and `test_page_without_grid_or_marker_raises`.
  - `test_page_count_reads_pagination` (Den Haag → 5, Delft → 1).
  - `test_normal_run_stops_city_at_page_with_nothing_new`, `test_single_page_city_makes_one_request`, `test_requests_use_sort_and_page_params` (page 1 has no `p`, page 2 has `p="2"`).
  - `test_full_read_reads_all_slugs_without_rotation` and `test_full_read_cap_sets_partial`; `test_normal_run_is_partial`.
  - `test_page1_404_skips_city`, `test_every_city_404_raises`, `test_later_page_404_ends_city`.
  - `test_gravenhage_resolves_to_den_haag` via `municipality_for_place`.
  - Run them; expected: fail (module missing).
- [ ] **Step 4: Implement** `vastgoed_nederland.py`. A normal run reads `city_slugs()` (rotated); per city, pages 1..`page_limit()`, stopping at the last page (`page_count`) or, when not a full read, at a page whose IDs are all in `self.known_ids`. A full read uses `city_slugs(rotate=False)[:max_full_read_cities]` (log when cut). `self.partial = not self.full_read or <a city or the slug list was cut by a cap>`. Page-1 404 skips the city (all cities 404 → `ValueError`); a later 404 ends that city. Register it in `SOURCE_FACTORIES`; add the policy entry with the comment.
- [ ] **Step 5: Run** `./.venv/Scripts/python.exe -m pytest tests -q`. Expected: all pass.
- [ ] **Step 6: Live check** once (see Global Constraints); record status and listing count.
- [ ] **Step 7: CLAUDE.md**: in the Scrapers bullet, a few words on `vastgoed_nederland` (route, newest-first paging per city, the shared slug mixin, the private-use limit); in Gentle scraping add it to the `stops_early` list.
- [ ] **Step 8: Commit** (`Add Vastgoed Nederland scraper`), with the attribution trailer.
