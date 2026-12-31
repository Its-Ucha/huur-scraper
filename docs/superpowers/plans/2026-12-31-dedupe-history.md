# Cross-source Duplicates and Listing History Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** One alert per home across sources, and a record of rent/area/availability changes with the previous rent shown on rent-change alerts.

**Architecture:** History is written inside `SQLiteStore.upsert_listing` into a new `listing_events` table. Duplicates are resolved per profile in `notify/dispatch.py` with a pure same-home matcher in `src/filtering/twins.py`.

**Tech Stack:** Python 3.12, SQLite, discord.py, unittest/pytest.

**Spec:** `docs/superpowers/specs/2026-12-31-dedupe-history-design.md`

## Global Constraints

- Schema changes follow CLAUDE.md: `CREATE TABLE IF NOT EXISTS` / inline `ALTER TABLE` in `SQLiteStore._init_db`; existing databases must start without manual steps.
- Storage stays one row per source advert; `dedupe_key()` and `ref()` are unchanged. Nothing is deleted.
- Same-home rule exactly as the spec: different sources; same municipality via `municipality_for_place`; same normalised street; house numbers equal when both present; rent on both within 5 % (`abs(a-b) <= 0.05 * max(a, b)`); area on both within `max(3, 0.05 * max(a, b))` m².
- `dispatch(..., record=False)` (CLI dry run) still writes nothing.
- Logs never carry applicant data; listing refs are fine.
- Tests: unittest style, temporary SQLite files as in the existing store/dispatch tests. Run `./.venv/Scripts/python.exe -m pytest tests -q` from the repo root.
- CLAUDE.md: update the Dedupe/alerting bullet (same-home skip) and the Storage bullet (`listing_events`).

## Review Focus

1. A source's listing whose price changes is still alerted (same source is never a twin), and its alert shows the previous rent.
2. Two different homes on the same street with no house numbers and different rent or area are both alerted.
3. A twin of a listing the profile marked Not interested or Applied is not alerted.
4. A listing whose place resolves to no municipality (or has no rent or no area) is never treated as a twin.
5. A dry-run dispatch records nothing, including skipped twins.

---

### Task 1: Listing history

**Files:**
- Modify: `src/storage/sqlite_store.py`, `src/models/listing.py`, `src/notify/dispatch.py`, `src/notify/discord_notifier.py`, `src/notify/base.py`, `CLAUDE.md`
- Test: `tests/test_listing_history.py`

**Interfaces:**
- Produces: table `listing_events(id INTEGER PRIMARY KEY AUTOINCREMENT, listing_ref TEXT NOT NULL, observed_at TEXT NOT NULL, kind TEXT NOT NULL, old_value TEXT, new_value TEXT)` with an index on `listing_ref`; kinds `"rent"`, `"area"`, `"available"`, `"unavailable"`.
- Produces: `SQLiteStore.get_listing_events(listing_ref: str) -> list[sqlite3.Row]` (oldest first) and `SQLiteStore.previous_rents(refs: Iterable[str]) -> dict[str, int]` (per ref, the `old_value` of its latest `rent` event, when that old value is a number).
- Produces: `Listing.previous_rent: int | None = None`, a transient field (not stored in `listings`), filled by `dispatch` before `notify_listing`.

- [ ] **Step 1: Write failing tests** in `tests/test_listing_history.py`:
  - `test_new_listing_writes_no_event`
  - `test_rent_change_writes_rent_event` (same source+id upserted at 2300 then 2150 → one `rent` event, old "2300", new "2150")
  - `test_area_change_writes_area_event`
  - `test_availability_flip_writes_events` (available → unavailable → available: two events, kinds in order)
  - `test_repeat_upsert_without_change_writes_nothing`
  - `test_previous_rents_returns_latest_old_rent`
  - `test_dispatch_fills_previous_rent` (a notifier stub sees `listing.previous_rent == 2300`)
  - `test_listing_embed_shows_previous_rent` (`build_listing_embed` text contains `was €2300` or the embed's money format for 2300) and `test_listing_embed_without_previous_rent_unchanged`
  - `test_existing_database_gets_events_table` (open a DB created without the table, e.g. by dropping it, and re-init)
  Run; expected: fail.
- [ ] **Step 2: Implement.** In `upsert_listing`, on insert look up the most recent other row with the same `source_site` + `source_listing_id` (by `last_seen_at`); write `rent`/`area` events for values that differ (`None` stored as NULL). On update, write `available`/`unavailable` when `is_available` flips. Same connection/transaction as the upsert. `dispatch` calls `previous_rents` once per dispatch for the candidates' refs. `build_listing_embed` shows the old rent beside the price when `previous_rent` is set and differs; `LogNotifier` logs it.
- [ ] **Step 3: Run** the full suite; expected: all pass.
- [ ] **Step 4: CLAUDE.md** Storage bullet: one sentence on `listing_events`.
- [ ] **Step 5: Commit** `Record listing history and show the previous rent`.

### Task 2: One alert per home across sources

**Files:**
- Create: `src/filtering/twins.py`, `tests/test_twins.py`
- Modify: `src/notify/dispatch.py`, `src/storage/sqlite_store.py`, `CLAUDE.md`
- Test: `tests/test_twins.py`, `tests/test_dispatch.py` (or the existing dispatch test file)

**Interfaces:**
- Consumes: Task 1's `dispatch` changes (keep them).
- Produces: `street_and_number(title: str) -> tuple[str, str | None]` (normalised street, house number or `None`), `same_home(a: Listing, b: Listing) -> bool`, both in `src/filtering/twins.py`.
- Produces: `SQLiteStore.get_alerted_listings(profile_id: int) -> list[Listing]` (listings joined on `profile_alerts.dedupe_key`).

- [ ] **Step 1: Write failing tests** in `tests/test_twins.py`:
  - `street_and_number`: `"Zwolsestraat 352"` → `("zwolsestraat", "352")`; `"Prinses Beatrixlaan 9 81"` → `("prinsesbeatrixlaan", "9")`; `"Jacob Gillesstraat 2582XW Den Haag"` → `("jacobgillesstraat", None)`; `"Churchilllaan"` → `("churchilllaan", None)`; `"Van Kinsbergenstraat 128"` → `("vankinsbergenstraat", "128")`.
  - `same_home`: true for Vastgoed Nederland `"Dedemsvaartweg 787"`, `'s-Gravenhage`, 2000, 95 vs Rotsvast `"Dedemsvaartweg"`, `Den Haag`, 2050, 96; false for the same source; false for house numbers 352 vs 354; false for rent 2000 vs 2200; false for area 95 vs 105; false when either rent or area is `None`; false when a place resolves to no municipality; false for different municipalities.
  - In the dispatch tests: `test_twin_of_alerted_listing_is_skipped_and_recorded`, `test_twin_of_marked_listing_is_skipped` (Not interested and Applied), `test_two_new_twins_send_one`, `test_same_source_price_change_still_alerts`, `test_dry_run_records_no_twin_skip`.
  Run; expected: fail.
- [ ] **Step 2: Implement** `twins.py` (street normalisation: strip a postcode `\d{4}\s?[A-Za-z]{2}`, strip the listing's city words, keep letters for the street, first number after the street as the house number) and the dispatch skip: per profile, the "seen homes" are `get_alerted_listings` plus the latest listing of every marked ref (`get_latest_listing`); a match with a `same_home` in that set from another source is recorded (when `record`) and skipped; a sent match joins the set.
- [ ] **Step 3: Run** the full suite; expected: all pass.
- [ ] **Step 4: CLAUDE.md** Dedupe/alerting bullet: the same-home skip in two sentences.
- [ ] **Step 5: Commit** `Send one alert per home across sources`.
