# Open Agency Sources Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add `rotsvast`, `interhouse` and `123wonen` as polite `SCRAPE` sources whose listings flow through the existing storage, matching and alerts.

**Architecture:** One scraper class per site in `src/scrapers/sites/`, registered in `SOURCE_FACTORIES`, with a policy entry in `sources.yaml`. Each task starts with a small recon that picks the data route (a JSON endpoint the site's own page uses, otherwise server-rendered cards) and saves a fixture. Then come the parser and paging tests and the implementation, and the task ends with one live run.

**Tech Stack:** Python 3.12, httpx, BeautifulSoup, unittest/pytest.

**Spec:** `docs/superpowers/specs/2026-12-31-open-agency-sources-design.md`

## Global Constraints

- No evasion: send only the project User-Agent (`settings.user_agent`, default `huur-scraper/0.1`). No browser-impersonating headers, no proxies, no challenge solving, no login, and nothing that robots.txt disallows.
- Every request goes through `BaseScraper.request_with_backoff` / `fetch_json` / `fetch_soup`. Never open your own httpx client in a scraper.
- Recon per task: at most 6 requests to the site in total, sequential, at least 3 s apart. Run it from a script outside the repo (the session scratchpad), never commit it, and only commit the saved fixtures.
- Terms check: read the site's terms of use or disclaimer page once. If it bans automated collection or scraping, stop before Step 1 and report `NEEDS_CONTEXT` with the quote and URL. The user decides.
- Policy entry: `mode: SCRAPE`, `min_interval_seconds: 1200`, `max_retries: 2`, `auto_disable_on_block: true`.
- Overview data only. Detail pages may be fetched only when the cards lack price, area or city, only for IDs not in `self.known_ids`, and at most 10 per run.
- National paged lists: `stops_early = True`, `max_pages = 3`, following the IkWilhuren pattern (`partial` and `known_ids`/`full_read` set by the runner). Use the site's own city filter for `self.scope.municipalities` instead, if the URL or request supports one.
- 123Wonen reads one city page per scope municipality: sorted, at most 5 per run. The slug is the municipality's main place, lowercased, with spaces as `-` (`Den Haag` → `den-haag`). An empty scope reads `den-haag` only.
- Normalisation follows CLAUDE.md:
  - `rent_price` is the base monthly rent (int euros) or `None`;
  - service costs go into `raw_features` as strings;
  - `bedrooms` is `None` unless the site states bedrooms;
  - availability comes from `map_status_to_available`;
  - a new place spelling goes into `src/config/municipalities.yaml` `places`;
  - rentals only, with parking, garage and storage objects skipped.
- Missing listing container on a 200 page (layout changed): raise `ValueError`. A present but empty container means 0 listings and is ok.
- Tests use unittest style with fixtures under `tests/fixtures/<source>/`. Build the scraper with `Mock(spec=Settings)` as in `tests/test_vbent.py`, and patch `fetch_soup`/`fetch_json` to test paging.
- Live check: run `./.venv/Scripts/python.exe -m src.main --once --sources <name>` exactly once, after the tests pass.
- CLAUDE.md: add each new source to the Scrapers bullet in a few words: its route and paging.

## Review Focus

1. A sale (`koop`) object appearing in a mixed list must be excluded, not stored as a rental with its sale price.
2. "Verhuurd", "Onder optie" and "Gereserveerd" cards are stored with `is_available=False`.
3. Parking spaces, garages and storage units (`parkeer`, `garage`, `berging`, case-insensitive) are skipped.
4. A layout change, meaning a 200 page without the listing container, raises `ValueError`. A city with no listings returns `[]`.
5. "Prijs op aanvraag" or a missing price gives `rent_price=None`, and the listing is still returned.

Every task's tests cover all five items where its site can produce that input.

---

### Task 1: Rotsvast

**Files:**
- Create: `src/scrapers/sites/rotsvast.py`, `tests/test_rotsvast.py`, `tests/fixtures/rotsvast/*`
- Modify: `src/scrapers/factories.py`, `src/config/sources.yaml` (the existing `rotsvast` entry → SCRAPE policy), `src/scrapers/base.py` (move HTML helpers), `src/scrapers/sites/mvgm.py`, `CLAUDE.md`

**Interfaces:**
- Produces: `fetch_soup(self, path_or_url: str, *, max_retries: int, params: dict | None = None) -> BeautifulSoup`, `absolute_url(self, href: str) -> str`, `_text(node) -> str` and `parse_price(text) -> int | None`, moved from `MvgmScraper` to `BaseScraper` with behaviour unchanged. `fetch_soup` accepts a full URL or a path relative to `self.base_url`. `MvgmScraper` keeps working through inheritance, and Tasks 2–3 use these helpers.
- Produces: `RotsvastScraper(BaseScraper)`, `source_name = "rotsvast"`, `base_url = "https://www.rotsvast.nl"`, `parse_card(card) -> Listing | None` or `parse_item(item: dict) -> Listing | None`, depending on the route recon picks.
- Recon starting points: `/wonen/` (server-rendered cards linking to `/wonen/object/<slug>/`, paged `/wonen/page/N/`), the page's `var api = {"url":"https://www.rotsvast.nl/api"}`, and the filter form (it has a rent/sale split and a city select).

- [ ] **Step 1: Recon and terms check** within the Global Constraints. Decide the route (API or cards), the rental-only filter and the city filter. Save one overview page or response as a fixture, plus a second page if paged. Record the route and the request counts in the report.
- [ ] **Step 2: Move the HTML helpers to `BaseScraper`.** Run `./.venv/Scripts/python.exe -m pytest tests/test_mvgm.py -q`. Expected: all pass, unchanged.
- [ ] **Step 3: Write failing tests** in `tests/test_rotsvast.py`:
  - `test_parse_listing_fields`: one rental from the fixture → `source_listing_id`, `source_url`, `title`, `city`, `rent_price` and `living_area_m2` equal the fixture's values.
  - `test_unavailable_status`: an "Onder optie" or "Verhuurd" card or item → `is_available is False`.
  - `test_skips_sale_and_parking`: a sale object and a parking object → `None`.
  - `test_price_on_request`: no price → `rent_price is None` and the listing is still returned.
  - `test_missing_container_raises`: HTML without the listing container → `ValueError`.
  - `test_stops_early_on_known_page`: only when the route pages nationally. With `full_read=False` and page 1 entirely in `known_ids`, there's 1 fetch and `partial is True`. With `full_read=True`, 3 fetches.
- [ ] **Step 4: Run them.** `./.venv/Scripts/python.exe -m pytest tests/test_rotsvast.py -q`. Expected: FAIL (ImportError).
- [ ] **Step 5: Implement `RotsvastScraper.search(self, max_retries: int = 2) -> list[Listing]`.** Register `"rotsvast": RotsvastScraper` and switch the policy entry to the SCRAPE values.
- [ ] **Step 6: Run** `./.venv/Scripts/python.exe -m pytest tests -q`. Expected: all pass.
- [ ] **Step 7: Live check** once (Global Constraints). Report the listing count and status.
- [ ] **Step 8: Update the CLAUDE.md Scrapers bullet and commit:** "Add Rotsvast scraper".

### Task 2: Interhouse

**Files:**
- Create: `src/scrapers/sites/interhouse.py`, `tests/test_interhouse.py`, `tests/fixtures/interhouse/*`
- Modify: `src/scrapers/factories.py`, `src/config/sources.yaml` (the existing `interhouse` entry → SCRAPE policy), `CLAUDE.md`

**Interfaces:**
- Consumes: the `BaseScraper` HTML helpers from Task 1.
- Produces: `InterhouseScraper(BaseScraper)`, `source_name = "interhouse"`, `base_url = "https://interhouse.nl"`.
- Recon starting points: `/aanbod/?offer=huur` (WordPress, about 39 card elements; filters post to `/wp-admin/admin-ajax.php`). A GET-able JSON route the page itself calls is preferred over HTML. Use an admin-ajax POST only if the page's own script sends exactly that request without a login nonce bound to a session. Otherwise parse the HTML cards.

- [ ] **Step 1: Recon and terms check**, as in Task 1 Step 1.
- [ ] **Step 2: Write failing tests** in `tests/test_interhouse.py`, with the same six test names and assertions as Task 1 Step 3, adapted to Interhouse fixtures. The stop-early test applies only if the route pages nationally.
- [ ] **Step 3: Run them.** Expected: FAIL (ImportError).
- [ ] **Step 4: Implement `InterhouseScraper.search(self, max_retries: int = 2) -> list[Listing]`.** Register `"interhouse": InterhouseScraper` and switch the policy entry.
- [ ] **Step 5: Run the full suite.** Expected: all pass.
- [ ] **Step 6: Live check** once. Report the count and status.
- [ ] **Step 7: Update CLAUDE.md and commit:** "Add Interhouse scraper".

### Task 3: 123Wonen

**Files:**
- Create: `src/scrapers/sites/wonen123.py` (a module name can't start with a digit), `tests/test_wonen123.py`, `tests/fixtures/123wonen/*`
- Modify: `src/scrapers/factories.py`, `src/config/sources.yaml` (new entry `123wonen` with the SCRAPE policy, placed after `interhouse`), `CLAUDE.md`

**Interfaces:**
- Consumes: the `BaseScraper` HTML helpers; `self.scope.municipalities` (a frozenset of municipality keys); `src.filtering.municipalities` (look up a key's `main_place`).
- Produces: `Wonen123Scraper(BaseScraper)`, `source_name = "123wonen"`, `base_url = "https://www.123wonen.nl"`, `city_slugs(self) -> list[str]` (sorted, at most 5, `["den-haag"]` when the scope is empty).
- Recon starting points: `/huurwoningen/in/den-haag` (about 28 card elements). The page references `https://www.123wonen.nl/assets/json/`. Check whether the cards hold the listings or whether a JSON file does.

- [ ] **Step 1: Recon and terms check**, as in Task 1 Step 1. Fixture: one city page, or the JSON it uses.
- [ ] **Step 2: Write failing tests** in `tests/test_wonen123.py`:
  - The Task 1 Step 3 tests for parsing, unavailable status, skipping sale and parking, price on request, and the missing container. No stop-early test.
  - `test_city_slugs`: scope `{"den-haag", "delft", "leidschendam-voorburg"}` → `["delft", "den-haag", "leidschendam"]`. An empty scope → `["den-haag"]`. A 7-municipality scope → length 5.
  - `test_search_reads_one_page_per_city_and_dedupes`: patched fetch, 2 cities sharing one listing → 2 fetches, and that listing appears once.
- [ ] **Step 3: Run them.** Expected: FAIL (ImportError).
- [ ] **Step 4: Implement `Wonen123Scraper.search(self, max_retries: int = 2) -> list[Listing]` and `city_slugs`.** Register `"123wonen": Wonen123Scraper` and add the policy entry.
- [ ] **Step 5: Run the full suite.** Expected: all pass.
- [ ] **Step 6: Live check** once with `--sources 123wonen`. Report the count and status.
- [ ] **Step 7: Update CLAUDE.md and commit:** "Add 123Wonen scraper".
