# Gentle Scraping and Quick Fixes Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Ask less of every site and react to blocks the way the site asks: slow down on 429, stop on two 403s in a row. Also see all of Wobeco, and stop `source_runs` growing without bound.

**Architecture:**
- **Pure helpers:** `src/scrapers/blocks.py` (Retry-After parsing, cool-down maths, streak counting) and `src/scrapers/quiet.py` (night interval).
- **`BaseScraper`** raises typed block and not-modified errors and no longer retries 403 or 429. It sends conditional headers when the runner gives it validators.
- **The runner** owns all per-source state in `bot_state`: disabled, cool-down, enabled-at, full-read time, validators, prune time. Paged scrapers report a short read through attributes that the runner sets and reads around `search()`.

**Tech Stack:** Python 3.12, httpx, BeautifulSoup, SQLite (WAL), discord.py 2.7.1, `zoneinfo` + `tzdata`.

**Spec:** `docs/superpowers/specs/2026-12-31-gentle-scraping-design.md`

## Global Constraints

- **No evasion of any kind:** no proxies, rotating identities, browser impersonation, CAPTCHA or Cloudflare bypass, and no retrying a 403 or 429 inside a run.
- **Request rates stay low** and sources stay sequential. A 5xx or a transport error keeps its current retry behaviour.
- **All new per-source state lives in `bot_state`**, under these keys:
  - `source_disabled:<name>` ("1" = off)
  - `source_cooldown_until:<name>` (ISO UTC)
  - `source_enabled_at:<name>` (ISO UTC)
  - `source_full_read_at:<name>` (ISO UTC)
  - `source_validators:<name>` (JSON `{url: {"etag": str, "last_modified": str}}`)
  - `source_runs_pruned_at` (ISO UTC)

  There are no new tables.
- **Exact `details` formats in `source_runs`:**
  - a blocked run: `blocked: status=403`, `blocked: status=403; action=disabled`, or `blocked: status=429; cooldown_until=<ISO UTC>`;
  - a not-modified run is `ok` with `listings=0,changed=0,not_modified=1`;
  - a short paged read is `ok` with `listings=N,changed=M,partial=1`.
- **Exact ops texts:**
  - `[SOURCE_BLOCKED] <name> - 403 forbidden` (first 403 of a streak);
  - `[SOURCE_BLOCKED] <name> - rate limited, cooling down until HH:MM UTC` (first 429 of a streak);
  - `[SOURCE_DISABLED] <name> after two 403s; re-enable with /source-enable`.

  `[SOURCE_RECOVERED]` and `[SOURCE_ERROR]` stay as they are.
- **Numbers:**
  - 429 cool-down: clamped to 900–86400 s. Without `Retry-After` it is 3600 × 2^(n−1), where n = consecutive 429 runs including this one.
  - Disable after 2 consecutive 403 runs, only when `auto_disable_on_block: true`.
  - Night window: 00:00–06:00 Europe/Amsterdam, effective minimum interval `max(min_interval_seconds, 7200)`.
  - Paged sources do a full read when the last one is older than 6 h.
  - Prune `source_runs` rows older than 30 days, once per 24 h.
  - Wobeco: `pageSize=100`, cap 5 pages.
- **DB work stays off the event loop.** Slash commands that touch the DB `defer()` first.
- **Commands run from the repo root.** Tests: `.\.venv\Scripts\python.exe -m pytest tests -q`. Baseline: all pass on `main`.
- **Commits:** an imperative, sentence-case subject and a short body. End with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.

## Review Focus

1. **Rows written before this change** (`blocked: Blocked with status 403 for x`) must never count toward a disable or a cool-down doubling. Only rows with `status=403` or `status=429` count. Owner: Task 1 (`trailing_count`).
2. **Daylight-saving change nights.** The quiet window uses the local clock in `Europe/Amsterdam`, including on the DST switch dates. Owner: Task 1.
3. **A garbage, past or huge `Retry-After`** gives a cool-down inside 900–86400 s and never crashes. Owner: Task 1.
4. **IkWilhuren's first-ever run** (no known ids) and a due full read both read every page. A short read keeps the unread listings dispatchable. Owner: Task 4.
5. **`/source-enable` on a source that isn't disabled** still clears any cool-down and sets the enabled-at marker. A single 403 right after enabling does not disable the source again. Owners: Tasks 3 and 6.

---

### Task 1: Pure helpers for blocks and quiet nights

**Files:**
- Create: `src/scrapers/blocks.py`, `src/scrapers/quiet.py`
- Modify: `requirements.txt` (add `tzdata==2025.2`, and check it installs into the venv)
- Test: `tests/test_blocks.py`, `tests/test_quiet.py`

**Interfaces:**
- Produces in `blocks.py`:
  - `MIN_COOLDOWN = 900`, `MAX_COOLDOWN = 86400`, `DEFAULT_COOLDOWN = 3600`, `DISABLE_AFTER_403 = 2`
  - `parse_retry_after(value: str | None, now: dt.datetime) -> int | None`: takes seconds or an HTTP date (`email.utils.parsedate_to_datetime`), and returns seconds from `now`. A missing value, garbage or a date in the past gives `None`.
  - `cooldown_seconds(retry_after: int | None, consecutive_429: int) -> int`
  - `block_status(details: str | None) -> int | None`: returns 403 or 429 when `details` starts with `blocked: status=403` / `blocked: status=429`, otherwise `None`.
  - `trailing_count(streak: list[tuple[str, str, str]], code: int, since: str | None) -> int`: counts the rows at the end of the streak (`run_at, status, details`) whose `block_status == code`, stopping at the first row that doesn't match. Only rows with `run_at > since` count, when `since` is given.
- Produces in `quiet.py`:
  - `QUIET_TZ = ZoneInfo("Europe/Amsterdam")`, `QUIET_START = 0`, `QUIET_END = 6`, `QUIET_MIN_INTERVAL = 7200`
  - `is_quiet(now_utc: dt.datetime) -> bool`
  - `effective_min_interval(min_interval_seconds: int, now_utc: dt.datetime) -> int`

- [ ] **Step 1: Write failing tests**

```python
def test_retry_after_seconds_and_date(self):
    now = dt.datetime(2026, 12, 31, 12, 0, tzinfo=dt.timezone.utc)
    self.assertEqual(parse_retry_after("120", now), 120)
    self.assertEqual(parse_retry_after("Thu, 31 Dec 2026 12:30:00 GMT", now), 1800)
    for bad in (None, "", "soon", "Thu, 31 Dec 2026 11:00:00 GMT", "-5"):
        self.assertIsNone(parse_retry_after(bad, now))

def test_cooldown_clamps_and_doubles(self):
    self.assertEqual(cooldown_seconds(None, 1), 3600)
    self.assertEqual(cooldown_seconds(None, 2), 7200)
    self.assertEqual(cooldown_seconds(None, 10), 86400)
    self.assertEqual(cooldown_seconds(60, 1), 900)
    self.assertEqual(cooldown_seconds(10**9, 1), 86400)
    self.assertEqual(cooldown_seconds(1800, 3), 1800)   # Retry-After wins over doubling

def test_trailing_count_ignores_old_format_and_respects_since(self):   # Review Focus 1, 5
    streak = [("t1", "blocked", "blocked: Blocked with status 403 for x"),
              ("t2", "blocked", "blocked: status=403"),
              ("t3", "blocked", "blocked: status=403")]
    self.assertEqual(trailing_count(streak, 403, None), 2)
    self.assertEqual(trailing_count(streak, 403, "t2"), 1)
    self.assertEqual(trailing_count([*streak, ("t4", "error", "boom")], 403, None), 0)
    self.assertEqual(trailing_count([("t1", "blocked", "blocked: status=429; cooldown_until=x")], 403, None), 0)

def test_quiet_window_local_time_including_dst(self):   # Review Focus 2
    # 2026-03-29 is the spring-forward night; 2026-10-25 falls back.
    utc = dt.timezone.utc
    self.assertTrue(is_quiet(dt.datetime(2026, 12, 31, 23, 30, tzinfo=utc)))   # 00:30 CET
    self.assertFalse(is_quiet(dt.datetime(2026, 12, 31, 5, 0, tzinfo=utc)))    # 06:00 CET
    self.assertTrue(is_quiet(dt.datetime(2026, 3, 29, 3, 30, tzinfo=utc)))     # 05:30 CEST
    self.assertFalse(is_quiet(dt.datetime(2026, 3, 29, 4, 0, tzinfo=utc)))     # 06:00 CEST
    self.assertTrue(is_quiet(dt.datetime(2026, 10, 25, 1, 30, tzinfo=utc)))    # 02:30 local, second pass
    self.assertEqual(effective_min_interval(900, dt.datetime(2026, 12, 31, 23, 30, tzinfo=utc)), 7200)
    self.assertEqual(effective_min_interval(10800, dt.datetime(2026, 12, 31, 23, 30, tzinfo=utc)), 10800)
    self.assertEqual(effective_min_interval(900, dt.datetime(2026, 12, 31, 12, 0, tzinfo=utc)), 900)
```

- [ ] **Step 2: Run them to make sure they fail.** Run `.\.venv\Scripts\python.exe -m pytest tests/test_blocks.py tests/test_quiet.py -q`. Expected: an ImportError.
- [ ] **Step 3: Implement both modules** and add `tzdata==2025.2` to `requirements.txt`. Install it with `.\.venv\Scripts\python.exe -m pip install tzdata==2025.2`. If that version can't be installed, use the newest available one and pin that.
- [ ] **Step 4: Run the tests and the full suite.** Expected: all pass.
- [ ] **Step 5: Commit** with "Add block and quiet-night helpers for the scraper".

---

### Task 2: Store support

**Files:**
- Modify: `src/storage/sqlite_store.py`
- Test: `tests/test_sqlite_store_runs.py` (new)

**Interfaces:**
- Produces in `SQLiteStore`:
  - `_init_db` adds `CREATE INDEX IF NOT EXISTS idx_source_runs_site_id ON source_runs(source_site, id)`.
  - `get_failure_streaks() -> dict[str, list[tuple[str, str, str]]]` now returns `(run_at, status, details)`. Update the runner's `_streak_age` and `_failure_was_announced`, and their tests, for the 3-tuples. Behaviour is otherwise unchanged.
  - `prune_source_runs(before: str) -> int`: deletes rows with `run_at < before`, but never a source's latest row or its latest row whose status is not in (`blocked`, `error`). Returns the number deleted.
  - `known_listing_ids(source_site: str) -> set[str]`: all stored `source_listing_id`s for that source, whatever their availability.
  - `touch_listings(source_site: str, since: str, now: str) -> int`: sets `last_seen_at = now` for that source's listings with `is_available = 1` and `last_seen_at >= since`. Returns the row count.

- [ ] **Step 1: Write failing tests**

```python
def test_prune_keeps_latest_and_last_good_per_source(self):
    # Source a: old ok, old error, old error (latest). Source b: old ok (latest).
    deleted = self.store.prune_source_runs(before="2026-12-01T00:00:00+00:00")
    remaining = ...  # rows per source
    # a keeps its latest error and its last ok (the streak start); b keeps its only row
    self.assertEqual(self.store.get_failure_streaks()["a"], [("<old error 2 run_at>", "error", "x")])

def test_streaks_carry_details(self): ...
def test_index_exists(self):   # PRAGMA index_list('source_runs') contains idx_source_runs_site_id
def test_touch_listings_only_recent_available_of_source(self): ...
def test_known_listing_ids(self): ...
```

- [ ] **Step 2: Run them to make sure they fail.** Run `.\.venv\Scripts\python.exe -m pytest tests/test_sqlite_store_runs.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement** the methods and the 3-tuple change, and update the runner helpers that read streaks.
- [ ] **Step 4: Run the full suite.** Expected: all pass, including `tests/test_runner.py`.
- [ ] **Step 5: Commit** with "Add source run pruning, streak details and listing touch to the store".

---

### Task 3: Block handling, quiet nights and run-log hygiene in the runner

**Files:**
- Modify: `src/scrapers/base.py`, `src/scrapers/runner.py`, `src/scrapers/registry.py` (`slowest_scrape_interval_seconds` returns `max(current, QUIET_MIN_INTERVAL)` when any SCRAPE source exists)
- Delete: `src/scrapers/source_health.py`, and its test if one exists
- Test: `tests/test_base_scraper.py`, `tests/test_runner.py`

**Interfaces:**
- Produces in `base.py`:
  - `SourceBlockedError(message: str, status_code: int, retry_after: int | None = None)`
  - `request_with_backoff` raises `SourceBlockedError` on the first 403 or 429, with no sleep and no retry. `retry_after = parse_retry_after(response.headers.get("Retry-After"), now)`.
- Produces in `runner.py`:
  - Per SCRAPE source, check in this order: selected → mode → factory → **disabled** → **cooling down** → **interval** (using `effective_min_interval`) → run.
  - A disabled source gets `SourceResult(status="skipped", details="disabled (403)")`. A cooling-down one gets `details="cooling down until HH:MM UTC"`. Neither writes a `source_runs` row.
  - **On a 429:**
    - n = `trailing_count(streak, 429, enabled_at) + 1`;
    - set `source_cooldown_until` = now + `cooldown_seconds(error.retry_after, n)`;
    - write the row `blocked: status=429; cooldown_until=<iso>`;
    - post the 429 ops text when `previous != "blocked"`.
  - **On a 403:**
    - n = `trailing_count(streak, 403, enabled_at) + 1`;
    - if `policy.auto_disable_on_block` and `n >= DISABLE_AFTER_403`, set `source_disabled` = "1", write `blocked: status=403; action=disabled`, and post `[SOURCE_DISABLED]`;
    - otherwise write `blocked: status=403`, and post the 403 ops text when `previous != "blocked"`.
  - **Skipped rows:** load `get_latest_source_runs()` once per cycle. Write a `skipped` row for a non-SCRAPE source only when its latest row isn't already `skipped` with the same details.
  - **Daily prune:** at the start of `run_all_sources`, if `source_runs_pruned_at` is missing or older than 24 h, call `prune_source_runs(now − 30 days)` and set the key.
  - `source_block_states(store, names: list[str], now: dt.datetime) -> dict[str, str]`: for `/status` (Task 6). It returns `"disabled (403)"` or `"cooling down until HH:MM UTC"` for affected sources only.
  - These apply to manual and CLI runs too, because all of them call `run_all_sources`.

- [ ] **Step 1: Write failing tests**

```python
# test_base_scraper.py
def test_403_raises_immediately_without_retry(self): ...   # one httpx.request call, no sleep beyond jitter, status_code == 403
def test_429_carries_retry_after(self): ...                # header "120" → error.retry_after == 120

# test_runner.py (use the existing fake-scraper and store helpers)
def test_two_403s_disable_source_and_post_once(self):
    # run 1: 403 → "[SOURCE_BLOCKED] x - 403 forbidden"; run 2 (interval passed): 403 → disabled
    self.assertEqual(self.store.get_state("source_disabled:x"), "1")
    self.assertIn("[SOURCE_DISABLED] x after two 403s; re-enable with /source-enable", self.ops)
    # run 3: skipped "disabled (403)", scraper not called, no new source_runs row

def test_403_without_auto_disable_never_disables(self): ...
def test_429_cools_down_with_retry_after_then_resumes(self): ...
def test_429_without_header_doubles(self): ...            # 3600 then 7200 (second 429 after cool-down)
def test_enabled_at_resets_403_count(self):               # Review Focus 5
    # two 403 rows, then set source_enabled_at after them → one new 403 does not disable
def test_night_interval_skips_until_two_hours(self): ...  # patch the runner's clock: 00:30 local, last attempt 30 min ago, min_interval 900 → skipped
def test_skipped_row_written_only_on_change(self): ...    # ALERT_INGEST source over 3 cycles → 1 row
def test_daily_prune_runs_once(self): ...
```

- [ ] **Step 2: Run them to make sure they fail.** Run `.\.venv\Scripts\python.exe -m pytest tests/test_base_scraper.py tests/test_runner.py -q`. Expected: the new tests FAIL.
- [ ] **Step 3: Implement.** The runner reads "now" through one module-level `_now()` (it already exists), so tests can patch it. Remove `SourceHealthTracker` and its imports.
- [ ] **Step 4: Run the full suite.** Expected: all pass.
- [ ] **Step 5: Commit** with "Stop on repeated 403s, cool down on 429 and slow down at night".

---

### Task 4: Stop paging early and keep short reads dispatchable

**Files:**
- Modify: `src/scrapers/base.py` (defaults), `src/scrapers/sites/ikwilhuren.py`, `src/scrapers/runner.py`
- Test: `tests/test_mvgm.py` (IkWilhuren paging) and `tests/test_runner.py`

**Interfaces:**
- Produces in `BaseScraper`:
  - class attribute `stops_early: bool = False`;
  - instance attributes the runner sets before `search()`: `known_ids: frozenset[str] = frozenset()` and `full_read: bool = True`;
  - an attribute the scraper sets: `partial: bool = False`.
- `IkwilhurenScraper.stops_early = True`. When `full_read` is False, `search()` stops after the first page on which every parsed id is in `known_ids`, and sets `partial = True`. A first run with no known ids reads every page.
- **Runner, for each run that is allowed:**
  - capture `started = _now()`;
  - set `scraper.known_ids = frozenset(store.known_listing_ids(name))` when `stops_early`;
  - set `scraper.full_read = not stops_early or full_read_at is None or older than 6 h`.

  After a successful search:
  - if `scraper.partial`, call `store.touch_listings(name, since=full_read_at, now=_now())` and add `,partial=1` to the details;
  - otherwise set `source_full_read_at:<name>` = `started`. This happens for every source, not only paged ones.

- [ ] **Step 1: Write failing tests**

```python
def test_stops_after_page_with_only_known_ids(self): ...      # page 1 all known, full_read False → 1 request, partial True
def test_full_read_reads_every_page(self): ...                # full_read True → all pages even if known
def test_first_run_without_known_ids_reads_every_page(self):  # Review Focus 4
def test_partial_read_touches_listings_and_marks_details(self): ...  # runner: listing from page 3 stays in get_dispatch_candidates
def test_full_read_at_written_after_full_read(self): ...
def test_full_read_due_after_six_hours(self): ...
```

- [ ] **Step 2: Run them to make sure they fail.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run the full suite.** Expected: all pass.
- [ ] **Step 5: Commit** with "Stop IkWilhuren paging early when nothing is new".

---

### Task 5: Wobeco reads every home

**Files:**
- Modify: `src/scrapers/sites/wobeco.py`
- Test: `tests/test_wobeco.py` (new; follow `tests/test_vbent.py`: `Mock(spec=Settings)`, the parse helper on a fixture dict, patched `fetch_json`)

**Interfaces:**
- `WobecoScraper`:
  - `page_size = 100` and `max_pages = 5`;
  - `query_url(page: int) -> str` builds the URL with only the filters `division=property`, `tmp_label NIN *`, `tmp_forrent EQ 1` and `po-api NE *`, sorted `ranking asc`, with `language=DUTCH`;
  - `parse_item(item: dict) -> Listing | None` holds today's per-item parsing and returns `None` for non-homes. A non-home has `property_type_1` in `{"Parkeergelegenheid", "Garage", "Berging"}`, or a type containing "parkeer" (case-insensitive);
  - `search()` reads page 0 and follows `payload["page"]["totalPages"]` up to `max_pages`, always in full (`stops_early` stays False).
- Parsing of the fields that already exist doesn't change.

- [ ] **Step 1: Write failing tests**

```python
def test_parse_item_fields(self): ...            # fixture with id, price, surface, num_bedrooms, city, street-zip-city
def test_parking_is_skipped(self):
    self.assertIsNone(self.scraper.parse_item({"data": {"id": 1, "property_type_1": "Parkeergelegenheid", ...}}))
def test_follows_total_pages_with_cap(self): ...  # totalPages 7 → 5 fetch_json calls, pageNumber 0..4
def test_query_has_no_price_or_type_filters(self):
    url = self.scraper.query_url(0)
    for gone in ("tmp_price", "tmp_property_type_1", "tmp_surface", "tmp_num_bedrooms"):
        self.assertNotIn(gone, urllib.parse.unquote(url))
    self.assertIn("pageSize=100", url)
```

- [ ] **Step 2: Run them to make sure they fail.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run the full suite**, then a live run of this source alone: `.\.venv\Scripts\python.exe -m src.main --once --sources wobeco` (or the documented `./scripts/run_once.ps1 --sources wobeco`). Expected: about 50 listings and status `ok`. Note the count in the report.
- [ ] **Step 5: Commit** with "Read every Wobeco home instead of ten pre-filtered ones".

---

### Task 6: Conditional requests, `/source-enable` and status

**Files:**
- Modify: `src/scrapers/base.py`, `src/scrapers/registry.py` (`SourcePolicy.conditional: bool = False`, read from YAML `conditional`), `src/scrapers/runner.py`, `src/config/sources.yaml`, `src/bot/commands.py`, `src/bot/embeds.py`, `CLAUDE.md`
- Test: `tests/test_base_scraper.py`, `tests/test_runner.py`, `tests/test_bot_helpers.py`

**Interfaces:**
- **`BaseScraper`:**
  - `validators: dict[str, dict[str, str]] | None = None`, where `None` means conditional requests are off;
  - for a GET with no JSON body and validators set, `request_with_backoff` sends `If-None-Match` / `If-Modified-Since` from `validators.get(key)`, where `key = str(httpx.URL(url, params=params))`;
  - a `304` raises `NotModifiedError(Exception)`;
  - a 2xx with `ETag` or `Last-Modified` stores them in `validators[key]`.
- **Runner:**
  - when `policy.conditional`, set `scraper.validators` from `source_validators:<name>`, or `{}` if there are none yet;
  - after a 2xx, save `scraper.validators` back;
  - on `NotModifiedError`:
    - write an `ok` row with `listings=0,changed=0,not_modified=1`;
    - call `touch_listings(name, since=full_read_at, now)`;
    - post `[SOURCE_RECOVERED]` if a failure was announced, exactly like an ok run.
  - The 6-hour full read of paged sources sends no validators. Paged sources never get `conditional: true` (see recon).
- **`/source-enable source:<str>`** (control only, `ensure_control`; defer first):
  - an unknown or non-SCRAPE source gets "Unknown source. Known: <comma-joined SCRAPE source names>";
  - otherwise, in a thread, set `source_disabled:<name>` to "0", set `source_cooldown_until:<name>` to "", set `source_enabled_at:<name>` to now, and reply "Re-enabled <name>.";
  - a disabled check treats "1" as off and anything else as on. A cool-down check treats an empty or past value as no cool-down.
- **`build_status_embed(..., source_states: Mapping[str, str] | None = None)`:** for a source in `source_states`, append ` · <state>` to its line. `/status` gets the states with `asyncio.to_thread(source_block_states, ...)`, passing the policy names from `load_source_policies(REGISTRY_FILE)`.
- **Recon for `conditional`:**
  - for each SCRAPE source that makes **one GET per run** (THRE, NRW Wonen, Verra, BPD Woningfonds; Vesteda is a POST and is skipped), make one ordinary request with the project's User-Agent from a scratch script outside the repo;
  - if it returns `ETag` or `Last-Modified`, make one repeat request with the validator;
  - set `conditional: true` only where the repeat returns `304`;
  - write down each source's result (headers seen, repeat status) in the report;
  - at most two requests per source, sequential, with a few seconds between sources.
- **`CLAUDE.md`:** update the Bot and Architecture bullets in the file's style. Cover:
  - the 403/429 behaviour and `/source-enable`;
  - the night interval;
  - stopping early, `partial` and `touch_listings`;
  - `conditional`;
  - `source_runs` pruning;
  - the removed `SourceHealthTracker`;
  - Wobeco reading everything.

- [ ] **Step 1: Write failing tests**

```python
def test_conditional_headers_sent_and_304_raises(self): ...
def test_validators_saved_after_200(self): ...
def test_not_modified_run_records_ok_and_touches(self): ...    # runner
def test_status_embed_shows_source_state(self):
    embed = build_status_embed(False, False, None, None, rows, (1, 1), source_states={"wobeco": "disabled (403)"})
    self.assertIn("wobeco** · blocked", ...); self.assertIn("disabled (403)", embed.fields[-1].value)
def test_source_block_states(self): ...  # disabled, cooldown in future, cooldown in past (absent), enabled "0" (absent)
```

- [ ] **Step 2: Run them to make sure they fail.**
- [ ] **Step 3: Implement**, then run the recon and set `conditional: true` where it qualifies.
- [ ] **Step 4: Run the full suite.** Expected: all pass.
- [ ] **Step 5: Commit** with "Add conditional requests, /source-enable and block states in /status".
- [ ] **Step 6: Watch the first deploy (the user, after merge).** Check `/status` and the ops channel for a day. No source should be disabled unless a site actually returned 403 twice.
