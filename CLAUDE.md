# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

A compliance-first rental listing aggregator for the Delft/The Hague area. Each run scrapes the enabled sources and stores every listing in SQLite with dedupe, then matches them against each user's search profile and posts new matches to that user's private Discord channel. In production it runs as a long-lived Discord bot (`python -m src.bot`) in Docker on a homelab, deployed through a Portainer Git stack (`docker-compose.yml`, `docs/deploy_portainer.md`). The bot's `tasks.loop` runs a scrape cycle every `SCRAPE_INTERVAL_MINUTES` in a worker thread.

## Commands

All commands must run from the repo root, because `REGISTRY_FILE` in `src/scrapers/factories.py` points to `src/config/sources.yaml` with a relative path and the default DB and log paths are relative too.

```powershell
./scripts/setup_local.ps1                         # create .venv + install requirements-dev.txt (Windows)
./scripts/run_once.ps1                            # one scrape cycle, all SCRAPE-mode sources
./scripts/run_once.ps1 --sources vbent,wobeco     # only selected sources
.\.venv\Scripts\python.exe -m src.main --listings --limit 100
.\.venv\Scripts\python.exe -m src.bot                      # run the Discord bot locally (needs DISCORD_* in .env)
docker exec huur-scraper python -m src.main --listings     # CLI inside the deployed container
```

Runtime dependencies are in `requirements.txt` (the Docker image installs only these). `requirements-dev.txt` adds pytest.

Tests use `unittest` style, and pytest is installed:

```powershell
.\.venv\Scripts\python.exe -m pytest tests
.\.venv\Scripts\python.exe -m pytest tests/test_vbent.py -k pagination
```

There is no linter or formatter configured. `test.py` at the root is a scratch script and not a test.

## Architecture

Pipeline: `src/bot/client.py::HuurBot.run_cycle` (or `main.py --once`) → `scrapers/runner.py::run_all_sources` (per source: `scraper.search()` → `storage/sqlite_store.py::upsert_listing`, no matching) → `notify/dispatch.py::dispatch` (per active profile: `filtering/rules.py::evaluate_listing(listing, profile)`, skip keys already in `profile_alerts`, `Notifier.notify_listing(profile, listing, match)`, and record the key only after a successful send). The bot uses `notify/discord_notifier.py`; the CLI uses `notify/base.py::LogNotifier` with `record=False` (a dry run).

- **Source registration is split across two places.** `src/config/sources.yaml` declares the policy for each source (`mode`, `max_retries`, `auto_disable_on_block`). `SOURCE_FACTORIES` in `src/scrapers/factories.py` maps the source name to its scraper class. The runner iterates over the YAML. Only `mode: SCRAPE` sources run (`policy/risk_policy.py::is_collection_allowed`). A YAML entry without a factory is logged as an `error` source run. `ALERT_INGEST` is a placeholder mode for gated sites and has no pipeline yet. `min_interval_seconds` is enforced by the runner against the source's last real attempt in `source_runs` (with `INTERVAL_GRACE` slack), also for manual `/scrape` runs; a source that isn't due shows as `skipped` in the summary but writes no row. Between 00:00 and 06:00 Europe/Amsterdam the minimum interval is at least 2 h (`scrapers/quiet.py`). Vb&t is `ALERT_INGEST` since it 403'd the homelab IP.
- **Scrapers** (`src/scrapers/sites/*.py`) subclass `BaseScraper`, set `source_name`, and implement `search(max_retries=...) -> list[Listing]`. Always go through `request_with_backoff` / `fetch_json`. They add jittered sleeps before every request, retry on 5xx, and raise `SourceBlockedError` on the first 403/429 (never retried). The runner handles that error (see Gentle scraping below). Most sources hit a JSON API with filters baked into the URL or request (for example the Wobeco query string, or the Vb&t `filter_properties` cookie in `VBentScraper.filter_template`), and are not HTML parsers. Scrapers receive a `SearchScope` (the union of the active profiles' municipalities); only Vb&t uses it (`vbent_area` picks a center place and radius). Vesteda's API ignores location, so it is effectively national. The exceptions are `bpd_woningfonds` and `ikwilhuren`, two sites on the same MVGM platform. They parse server-rendered listing cards with BeautifulSoup through the shared `sites/mvgm.py` base. Ikwilhuren only reads its first `max_pages` (3) newest-first pages, because the full national list has 100+ pages. Wobeco reads every home (`pageSize=100`, at most 5 pages), not ten pre-filtered ones.
- **Gentle scraping** (`scrapers/blocks.py`, `runner.py`): a 403 or 429 is never retried inside a run. The runner records a `blocked: status=...` row. Two consecutive 403 runs disable the source when `auto_disable_on_block` is true (`source_disabled:<name>` in `bot_state`, `[SOURCE_DISABLED]` ops message). A 429 sets `source_cooldown_until:<name>` (`Retry-After`, else 1 h doubling, clamped to 15 min–24 h). Neither writes a `source_runs` row while skipped. A control user clears both with `/source-enable source:<name>`, which also sets `source_enabled_at:<name>` so older blocks no longer count and the next block announces again; `/status` shows disabled or cooling-down sources. Paged sources set `stops_early` (Ikwilhuren): the runner passes `known_ids`/`full_read`, the scraper stops at the first page with nothing new and sets `partial`, and the run is `ok` with `partial=1` and `touch_listings` keeps the unread listings fresh. A full read is forced when `source_full_read_at:<name>` is older than 6 h. A source with `conditional: true` in `sources.yaml` sends `If-None-Match`/`If-Modified-Since` (`BaseScraper.validators`, stored in `source_validators:<name>`); a 304 raises `NotModifiedError` and the run is `ok` with `not_modified=1`, after `touch_listings`. Only single-GET sources may set it, and recon (2026-12-31) found that THRE, NRW and BPD send no validators and Verra was unchecked (403 from the dev IP), so it is off everywhere. `source_runs` rows older than 30 days are pruned once per 24 h. `SourceHealthTracker` is gone; streaks come from `source_runs`.
- **Normalization conventions for `Listing`:** `rent_price` is the base monthly rent. Service and parking charges go into `raw_features` (all values are strings). Do not infer `bedrooms` from total rooms; leave it `None`. Use `map_status_to_available` for status strings in Dutch or English.
- **Matching** (`filtering/rules.py`): a *hard match* needs price ≤ `profile.max_rent_eur`, area ≥ `profile.min_size_m2`, a listing place in one of `profile.municipalities`, and availability. A *close match* allows +10% price and −10% area. Places resolve to municipalities through `src/config/municipalities.yaml` (`filtering/municipalities.py::municipality_for_place`), so add new spellings there as `places`. The first entry of `places` is the name Vb&t geocodes.
- **Dedupe/alerting:** `Listing.dedupe_key()` is `source:id:city:price:area`. Each profile gets a key once (`profile_alerts`), so a price or area change produces a new row and a new alert, which is intentional. Dispatch only considers available listings seen within 3 × the slowest source interval, at least 6 h (`stale_window` with `max(slowest, QUIET_MIN_INTERVAL)`). Each alert has **Applied** / **Not interested** buttons (`bot/listing_actions.py`, `DynamicItem`s whose `custom_id` is `ls:<action>:<source>:<id>`, so they survive restarts). Marks live in `listing_marks`, keyed on `Listing.ref()` (`source:id`), so they outlast price changes: dispatch never alerts not-interested listings and sends applied ones already restyled. Applied alerts get pinned so the weekly clear keeps them; `/listings status:` filters by mark. Saving a profile calls `HuurBot.schedule_dispatch` → `run_dispatch`, which waits for the cycle lock, so already-online matches are posted within seconds.
- **Profiles:** one per Discord user (`profiles` table, `models/profile.py`). The `/profile` panel lives in `bot/profile_views.py`; channel creation and archiving is in `bot/profile_channels.py`. A channel the bot can't reach auto-pauses its profile (`[PROFILE_ERROR]`). Delete archives the channel read-only and pings control users (`[PROFILE_DELETED]`). The first start seeds a profile from `.env` (`bot/seeding.py`) and marks every stored listing as sent.
- **Bot:** `src/bot/client.py` (`HuurBot`: scheduler loop, and `run_cycle` guarded by an `asyncio.Lock`, so a second request raises `CycleBusyError`), `commands.py` (thin slash handlers), `embeds.py`/`checks.py` (pure, unit-tested). `DiscordNotifier` is called from the worker thread and posts via `run_coroutine_threadsafe`. Never call it from the event loop thread. Ops messages (`[SOURCE_BLOCKED]`/`[SOURCE_ERROR]`/`[SOURCE_RECOVERED]`) fire only when a source's status changes, based on its current failure streak in `source_runs` (`get_failure_streaks`). `[SOURCE_BLOCKED]` posts on the first block, `[SOURCE_ERROR]` only once a source has been erroring for `ERROR_ALERT_AFTER` (45 min, in `runner.py`; Vb&t's API is down ~20 min around every hour), and `[SOURCE_RECOVERED]` only after a failure that was announced. The paused flag is in the `bot_state` table. A second loop (`clear_loop`, every 15 min) deletes the bot's own unpinned messages from every profile channel once a week (`LISTINGS_CLEAR_DAY`/`LISTINGS_CLEAR_HOUR_UTC`) and keeps the last run in `bot_state.listings_cleared_at`, so a slot missed while the bot was down still runs after it starts again.
- **Storage:** the SQLite schema is created and migrated inline in `SQLiteStore._init_db` with `ALTER TABLE` when a column is missing. Add new columns the same way. The database runs in WAL mode so slash commands can read while the cycle writes; slash commands that touch the DB `defer()` first, because Discord drops an interaction not answered within 3 seconds. Every source attempt also writes a row to `source_runs`. Key/value bot state lives in `bot_state` (`get_state`/`set_state`).
- **Config:** `src/config.py` (`load_settings`, frozen `Settings` dataclass from `.env`) is a module that sits beside the `src/config/` data directory, which holds only YAML. `.env.example` lists every variable. The `.env` matching values (`MAX_RENT_EUR`, `ALLOWED_CITIES`, …) are only defaults for new profiles and the one-time seed.

## Adding a source

Follow `docs/source_onboarding.md`:
1. Add `src/scrapers/sites/<name>.py`.
2. Register the class in `SOURCE_FACTORIES` in `src/scrapers/factories.py`.
3. Add a conservative policy entry to `sources.yaml`.
4. Test it on its own with `--sources <name>`, or with `/scrape sources:<name>` in Discord.

If the site blocks the scraper or is unstable, switch it to `ALERT_INGEST` and don't add evasion. Keep request rates low. For a parser unit test, follow `tests/test_vbent.py`: build the scraper with `Mock(spec=Settings)`, call the parse helper on a fixture dict, and patch `fetch_json` to test pagination.
