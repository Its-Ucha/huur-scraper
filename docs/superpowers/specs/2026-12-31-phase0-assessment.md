# Phase 0 assessment: huur-scraper as it is today

**Date:** 2026-12-31
**Scope:** Read-only inspection of the repository against `docs/handoff.md`. Nothing was changed.
**Test run:** `python -m pytest tests -q` → **226 passed in 8.46s** (Windows, `.venv`, Python 3.13 locally; the image uses 3.12).

The handoff was written before anyone looked at this repo. Where it and the code disagree, the code is the source of truth. The biggest disagreements are listed in §7 and §10.

---

## 1. Runtime flow today

One process, one container, one SQLite file.

**Production entry point: `python -m src.bot`** (`Dockerfile` `CMD`)
- `src/bot/__main__.py:14` `main()` → `load_settings()` → `configure_logging()` → `validate_bot_settings()` (`src/bot/checks.py:19`) → `SQLiteStore(settings.database_path)` → `HuurBot(settings, store).run(token)`.
- `HuurBot` (`src/bot/client.py:40`) is a `discord.Client` with an `app_commands.CommandTree`.
  - `setup_hook` (`client.py:73`) registers slash commands, registers the `ListingActionButton` dynamic item, and syncs commands to the single guild.
  - `on_ready` (`client.py:83`, first connect only) resolves the ops channel (ops → old alert channel → log only), builds `DiscordNotifier`, runs `seed_profile_from_settings` in a thread, then starts `scrape_loop` and (if enabled) `clear_loop`.
- **Scheduler:** `scrape_loop` is a `discord.ext.tasks.loop` (`client.py:219`), interval replaced by `SCRAPE_INTERVAL_MINUTES` in `__init__` (`client.py:53`). First tick waits `FIRST_RUN_DELAY_SECONDS = 30` (`client.py:224-227`). `scheduled_tick` (`client.py:204`) catches everything so the loop never dies; skips when `bot_state.paused = "1"`.
- **Cycle lock:** `run_cycle` (`client.py:142`) raises `CycleBusyError` if `_cycle_lock` (an `asyncio.Lock`) is held; otherwise it holds the lock for scrape + dispatch. `run_dispatch` (`client.py:178`) *waits* for the lock instead (used after a profile save via `schedule_dispatch`, `client.py:199`).
- **Worker thread:** all blocking work runs via `asyncio.to_thread`: `run_all_sources` (`client.py:149`), `dispatch` (`client.py:161`), store reads. Scrapers use synchronous `httpx.request` plus `time.sleep` jitter (`src/scrapers/base.py:61,72`).
- **Scrape:** `run_all_sources` (`src/scrapers/runner.py:72`) re-reads `sources.yaml` each cycle; per source, in YAML order, sequentially:
  1. skip if not selected;
  2. non-`SCRAPE` mode → write a `skipped` row to `source_runs` (`runner.py:97-105`);
  3. no factory → `error` row "no scraper adapter" (`runner.py:107-119`);
  4. `min_interval_seconds` not elapsed since last real attempt (+60 s grace) → `skipped` in the summary, **no** row (`runner.py:123-130`);
  5. `scraper.search(max_retries)` → `store.upsert_listing` per listing → `ok` row; `SourceBlockedError` → `blocked` row; any other exception → `error` row. Ops messages are decided from the persisted failure streak (`runner.py:165,182,196`).
  The runner never matches or alerts.
- **Dispatch:** `dispatch` (`src/notify/dispatch.py:249`): candidates = `is_available = 1 AND last_seen_at >= now - stale_after` (`sqlite_store.py` `get_dispatch_candidates`); `stale_after = 3 × max(interval, slowest SCRAPE min_interval)` (`dispatch.py:225`). Per active profile: `evaluate_listing` → skip keys in `profile_alerts` → not-interested marks are recorded silently → `notifier.notify_listing` → `record_alert` only after a successful send. `ChannelUnavailableError` pauses the profile and posts `[PROFILE_ERROR]`.
- **Notifier threading:** `DiscordNotifier` is called from the worker thread and posts with `run_coroutine_threadsafe` (30 s timeout). Never call it from the loop thread.
- **Clear loop:** `clear_loop` every 15 min (`client.py:284`) → `_clear_if_due` (`client.py:238`): compares `bot_state.listings_cleared_at` with the last scheduled slot (`checks.py:41`), records first, then purges the bot's own unpinned messages in every profile channel (`client.py:270`). First start only initialises the timestamp.

**CLI entry point: `python -m src.main`** (`src/main.py:83`)
- `--listings [--limit N]` prints recent rows. `--once`/default runs `run_all_sources` with a `LogNotifier` and **no scope** (so Vb&t would use its default area), then `dispatch(record=False)`: a dry run that logs matches and writes no `profile_alerts`. Note: `--once` is parsed but not checked; any non-`--listings` invocation runs a cycle.

---

## 2. Sources

`src/config/sources.yaml` has 14 entries; `SOURCE_FACTORIES` (`src/scrapers/factories.py:18`) has 8.

| Source | Mode | Factory | Style | Reach | Parser tests |
|---|---|---|---|---|---|
| thehaguerealestate | SCRAPE | yes | JSON API, `object_status=AVAILABLE`, one request | Agent, Den Haag area | image only (`test_scraper_images.py`) |
| wobeco | SCRAPE | yes | JSON API; **filters baked into URL** (Appartement, ≥1 bedroom, ≥40 m², ≤ €1150), `pageSize=10&pageNumber=0`, no paging | Agent, Den Haag area | none |
| nrw_wonen | SCRAPE | yes | JSON API (`admin.nrw-wonen.nl/api/v1/aanbod`), one request | Agent, Den Haag area | none |
| interhouse | ALERT_INGEST | no | — | — | — |
| rotsvast | ALERT_INGEST | no | — | — | — |
| verra | SCRAPE | yes | JSON API (`realtime-listings/consumer`) | Agent, Den Haag area | yes (`test_verra.py`) |
| funda | ALERT_INGEST | no | — | — | — |
| woonnet_haaglanden | ALERT_INGEST | no | — | — | — |
| pararius | ALERT_INGEST | no | — | — | — |
| huurwoningen | ALERT_INGEST | no | — | — | — |
| vesteda | SCRAPE | yes | JSON POST, `pageSize=200`, one page; API ignores location | National | yes (`test_vesteda.py`) |
| vbent | ALERT_INGEST (blocked 2026-10-30) | yes | JSON API + `filter_properties` cookie, paginated (≤100 pages), uses `SearchScope` | Scoped by profile municipalities | yes (`test_vbent.py`) |
| bpd_woningfonds | SCRAPE | yes | HTML cards (MVGM base, BeautifulSoup), one unpaginated page | National | yes (`test_mvgm.py`) |
| ikwilhuren | SCRAPE | yes | HTML cards (MVGM base), first 3 newest pages | National (partial: newest ~3 pages of 100+) | yes (`test_mvgm.py`) |

**The handoff's source list is stale.** It names five working sources (NRW Woningen, Vesteda, Huurwoningen, BPD, IkWilhuren). In reality:
- There are **7 SCRAPE sources**: thehaguerealestate, wobeco, nrw_wonen, verra, vesteda, bpd_woningfonds, ikwilhuren.
- **Huurwoningen has no scraper** (ALERT_INGEST placeholder). So do funda, pararius, interhouse, rotsvast, woonnet_haaglanden.
- **Vb&t has a scraper but is switched off** after a 403 on the homelab IP; the YAML comment says not to work around it.
- `ALERT_INGEST` means "gated, no pipeline yet" (`policy/risk_policy.py:16`). Nothing ingests e-mail alerts today.

Four of seven active sources are Den Haag agents; only Vesteda, BPD and IkWilhuren are national.

---

## 3. Data model

All schema lives in `SQLiteStore._init_db` (`src/storage/sqlite_store.py:46`). WAL mode, `synchronous=NORMAL`, a new connection per call, no ORM, no migration tool (only one inline `ALTER TABLE`, for `listings.is_available`). No secondary indexes beyond primary keys.

| Table | Columns | Notes |
|---|---|---|
| `listings` | `dedupe_key TEXT PK`, `source_site`, `source_listing_id`, `source_url`, `title`, `city`, `rent_price INT`, `living_area_m2 INT`, `rooms_total INT`, `bedrooms INT`, `available_from TEXT`, `raw_features TEXT (JSON)`, `is_available INT`, `first_seen_at`, `last_seen_at`, `last_changed_at`, `listing_status TEXT` | One row per *dedupe key*, not per advert |
| `source_runs` | `id PK AUTOINCREMENT`, `source_site`, `run_at`, `status` (`ok`/`blocked`/`error`/`skipped`), `details` | Append-only, never pruned |
| `bot_state` | `key PK`, `value` | `paused`, `listings_cleared_at`, `profiles_seeded` |
| `profiles` | `id PK`, `owner_user_id UNIQUE`, `channel_id`, `max_rent_eur`, `min_size_m2`, `preferred_bedrooms`, `allow_close_match`, `municipalities TEXT` (JSON list of keys), `paused`, `created_at`, `updated_at` | One per Discord user |
| `profile_alerts` | `(profile_id, dedupe_key) PK`, `sent_at` | "Alerted once" ledger |
| `listing_marks` | `(profile_id, listing_ref) PK`, `state` (`applied`/`not_interested`), `marked_at` | Keyed on `source:id`, survives price changes |

**Models.** `Listing` (`src/models/listing.py:8`) is a dataclass mirroring the table; `raw_features: dict[str, str]` carries street, house_number, postal_code, district, image_url, service/parking costs, property type, etc. `Profile` (`models/profile.py`) and `ListingMark` (`models/mark.py`) are frozen dataclasses. There is no property-type field and no coordinates/postcode column; address bits are only in `raw_features`.

**Keys.**
- `dedupe_key()` = `source_site:source_listing_id:city_lower:price:area` (`listing.py:26`).
- `ref()` = `source_site:source_listing_id` (`listing.py:32`).

**What history is kept (precisely):**
- Same key seen again → `UPDATE` in place: `last_seen_at` refreshed; `last_changed_at` bumped only if title, rent, area, availability or status changed (`sqlite_store.py:184-216`). Title/status/availability changes **overwrite** the previous values; no record of the old value.
- Rent, area or city change → **a new row** with a new key and a fresh `first_seen_at`. The old row is left untouched with its old `last_seen_at`. The two rows are not linked except by sharing `source_site`+`source_listing_id`, so a crude price history can be reconstructed from `listings` grouped by `ref`, but nothing reads it that way.
- A listing that disappears from a source is **never marked unavailable**. "Gone" is inferred only by `last_seen_at` falling outside `stale_after`.
- No cross-source dedupe at all: the same flat on two sites gives two rows and two alerts.

---

## 4. Discord surface

**Slash commands** (`src/bot/commands.py`, guild-scoped):

| Command | Options | Who | Notes |
|---|---|---|---|
| `/listings` | `limit` 1-25 (default 10), `status` new/applied/not_interested/all | anyone with a profile | ephemeral, `defer` first |
| `/status` | — | anyone | scheduler state, last run per source, profile counts |
| `/profile` | — | anyone | create panel or edit panel (numbers modal, city picker, pause, delete) |
| `/profiles` | — | control | list all profiles |
| `/scrape` | `sources` (comma list, validated against `SOURCE_FACTORIES`) | control | runs `run_cycle`, replies with summary embed |
| `/pause`, `/resume` | — | control | flips `bot_state.paused` |

Control = `DISCORD_CONTROL_USER_IDS` or `DISCORD_CONTROL_ROLE_ID` (`checks.py:12`).

**Views and buttons**
- Alert buttons: `ListingActionButton` `DynamicItem`, `custom_id = ls:<applied|not_interested|undo>:<source>:<id>` (`listing_actions.py:31,41`), max 100 chars (else sent without buttons). Owner-only (`owns_alert_channel`). Applied → recolour + pin; undo → unpin.
- `/profile` views (`profile_views.py`): `CreateProfileView`, `ProfilePanel`, `NumbersModal`, `CitiesView` (municipality multi-selects, **max 4 menus × 25 = 100 options**, `checks.py:55`), `ConfirmDeleteView`.
- Per-profile private channel under category `HUUR_CATEGORY_NAME` (`profile_channels.py:11`); delete renames to archived and makes it read-only (`profile_channels.py:41`).

**Alert embed** (`notify/discord_notifier.py:90`): title links to the advert; fields Price, Area, (Rooms), (Bedrooms), City, (Available), (Type), (Furnishing), Site, Score, (Address); thumbnail from `image_url`; footer "Hard match"/"Close match" (+ "· Applied"); green/gold/blurple/grey colours.

**Ops messages:** `[SOURCE_BLOCKED]`, `[SOURCE_ERROR]`, `[SOURCE_RECOVERED]`, `[CYCLE_ERROR]`, `[DISPATCH_ERROR]`, `[CLEAR_ERROR]`, `[PROFILE_ERROR]`, `[PROFILE_DELETED]`.

---

## 5. Config, logging, deployment

- **Settings** (`src/config.py:8`, frozen dataclass from `.env`): `database_path`, `user_agent`, `max_workers`, `request_timeout_seconds`, `max_rent_eur`, `min_size_m2`, `preferred_bedrooms`, `allow_close_match`, `allowed_cities`, `log_level`, `log_file_path`, `log_to_console`, `discord_bot_token`, `discord_guild_id`, `discord_alert_channel_id`, `discord_ops_channel_id`, `discord_mention_user_ids`, `discord_control_user_ids`, `discord_control_role_id`, `scrape_interval_minutes`, `listings_clear_weekday`, `listings_clear_hour_utc`, `huur_category_name`. Matching values are only defaults for new profiles and the one-time seed.
- **YAML data:** `src/config/sources.yaml`, `src/config/municipalities.yaml` (**50 Zuid-Holland municipalities only**, each with `places` and lat/lon). Both loaded by **relative path** (`factories.py:16`, `filtering/municipalities.py:12`).
- **Logging** (`src/logging_setup.py`): stdlib text formatter `time | level | logger | message`, optional rotating file (5 MB × 3), console. Not structured. Request URLs are logged at INFO.
- **Image** (`Dockerfile`): `python:3.12-slim`, installs `requirements.txt` only (httpx, bs4, pydantic, python-dotenv, PyYAML, discord.py), copies `src/`, runs as uid 1000, `WORKDIR /app` (makes relative paths work), stdout logging, DB at `/app/data/huur_scraper.db` on volume `huur-data`.
- **Compose:** one service `huur-scraper`, `pull_policy: build`, `stop_signal: SIGINT`, 40 s grace, json-file logs 10 MB × 3. No ports exposed.
- **Portainer** (`docs/deploy_portainer.md`): Git stack on `main`, GitOps polling, env loaded from a local `.env` into stack variables. Every push to `main` rebuilds and restarts the bot.

---

## 6. Tests

226 tests, all passing, `unittest` style run by pytest. Covered well: runner (intervals, streaks, ops rules), dispatch, rules, municipalities, scope, store (profiles, marks, state, concurrency under WAL), bot client (cycle lock, clear loop), embeds/checks, profile views/channels, listing actions, seeding, notifier, config, base scraper backoff.

Scraper parser coverage:
- **Full parser tests:** vbent, verra, vesteda, bpd_woningfonds + ikwilhuren (`test_mvgm.py`).
- **Image field only:** thehaguerealestate.
- **None:** **wobeco, nrw_wonen**.

No fixtures from real responses are stored as files; tests build dicts/HTML inline. No live/integration tests. No test asserts the Discord message format end to end beyond `build_listing_embed` units.

---

## 7. Handoff gap map

### By phase

| Phase | State | Where it would land |
|---|---|---|
| 0 Inspection | this document | — |
| 1 Stabilise/standardise | **Partly exists.** Common schema (`Listing`), registry (`sources.yaml` + `SOURCE_FACTORIES`), crawl-run tracking (`source_runs`), health/ops alerts, backoff, compliance modes all exist. Missing: parser tests for wobeco/nrw_wonen/thehaguerealestate, required-field validation, zero-listings alert, structured logs, property-type normalisation, wobeco's hardcoded filters. | `scrapers/runner.py`, `scrapers/base.py`, `models/listing.py`, `tests/` |
| 2 Discovery foundation | **Missing.** No search API client, no candidate store. | new `src/discovery/`, new tables in `sqlite_store.py`, ops/Discord notification |
| 3 Source intelligence & approval | **Missing.** Approval today = a human editing `sources.yaml` and adding a Python class, then a Git push. | new `sources`/candidate tables; `/sources` commands in `commands.py` |
| 4 Dynamic integrations | **Partly.** Adapter subclassing works and is cheap (MVGM shows a reusable family base). No config-driven/generic adapters; adding a source always means code + deploy. | `scrapers/sites/`, `factories.py`, `registry.py` |
| 5 Rental intelligence | **Mostly missing.** No canonical property vs advert split, no observation history, no geocoding, no cross-source dedupe. Municipality resolution covers Zuid-Holland only. | `storage/sqlite_store.py`, `models/`, `filtering/municipalities.py`, `config/municipalities.yaml` |
| 6 Application automation | **Missing**, apart from a manual "Applied" mark. | new package; would reuse `listing_marks` as the user-facing status seed |
| 7 Hardening | **Partly.** Restart-safe loops, alert-after-send idempotency, WAL. Missing: backups, retention (`source_runs`, `listings` grow forever), indexes, security review of any new PII. | `sqlite_store.py`, compose, docs |

### By handoff entity (§6.1)

| Entity | State | Today's equivalent |
|---|---|---|
| `sources` | partly | `sources.yaml` (policy only: mode, interval, retries) |
| `source_endpoints` | missing | URLs hardcoded in each scraper class |
| `source_discovery_events` | missing | — |
| `source_crawl_runs` | exists (thin) | `source_runs` (status + free-text details; no duration/counts as columns) |
| `listings` (canonical) | missing | — |
| `source_listings` | partly | `listings` table is really per-advert-per-price |
| `listing_observations` | missing | price/area changes leave orphan rows; others overwrite |
| `property_types` | missing | `raw_features.property_type`/`asset_type` for some sources |
| `locations` | missing | `city` + `raw_features` address bits; municipality lookup by place name |
| `applicant_profiles` | missing | `profiles` are *search* profiles, not applicant data |
| `documents` | missing | — |
| `applications` | partly | `listing_marks` state `applied` |
| `application_events` | missing | — |

### Proposed stack vs. what's here

| Proposed | Replaces something working? | Comment |
|---|---|---|
| PostgreSQL | **Replaces** SQLite store (559 lines, 226 tests lean on it) | SQLite+WAL is adequate for one writer and current volume. Postgres becomes useful if a second process writes (dashboard actions, workers). |
| PostGIS | adds | Only needed once coordinates exist; lat/lon distance on ~thousands of rows works without it. |
| Redis / Celery | **Replaces** `tasks.loop` + `asyncio.Lock` scheduler | Current scheduler is simple and tested; no queue need yet. |
| Scrapy | adds (parallel framework) | Every current source is 1-3 HTTP requests; httpx + BeautifulSoup already suffices. |
| Playwright | adds | Needed only for application automation or JS-only sites; heavy image (~1 GB+). |
| FastAPI | adds | Natural home for a dashboard API; nothing to replace. |
| React + TS | adds | New build toolchain in a repo that has none. |

---

## 8. Must-not-change list

1. **Alert embed shape and colours** (`discord_notifier.py:90`): fields, footer labels, applied/not-interested restyle.
2. **Button custom_ids** `ls:<applied|not_interested|undo>:<source>:<id>`: old messages in channels depend on them after restarts. Therefore **`source_site` names and `source_listing_id` values must stay stable** (a rename orphans buttons and marks).
3. **Alert-once semantics:** a profile gets each `dedupe_key` once; record only after a successful send; a price/area change re-alerts on purpose; not-interested listings are never re-sent; applied ones are sent restyled.
4. **`dedupe_key` format**, since `profile_alerts` rows store it. Changing it would re-alert everything (or needs a migration that rewrites `profile_alerts`).
5. **Profiles and private channels:** one per user, auto-pause on unreachable channel, archive on delete with `[PROFILE_DELETED]`.
6. **Weekly clear** of unpinned bot messages, catch-up after downtime, applied alerts pinned to survive it.
7. **Ops message rules:** fire on status change only; `[SOURCE_BLOCKED]` on first block, `[SOURCE_ERROR]` after 45 min, `[SOURCE_RECOVERED]` only after an announced failure.
8. **Compliance stance:** only `SCRAPE` sources run; blocked/unstable sources go to `ALERT_INGEST` with no evasion; `min_interval_seconds` enforced even for manual `/scrape`; jittered sleeps; honest User-Agent.
9. **CLI dry run** (`src.main`) records nothing.
10. **Single-container Portainer deploy from `main`** keeps working at each step.

---

## 9. Smallest safe integration points

**Discovery (Phases 2-3).**
- Attach as a separate, slower `tasks.loop` in `HuurBot` (like `clear_loop`), running in a thread, or as a `/discovery run` control command. Write candidates to new SQLite tables (`source_candidates`, `source_discovery_events`) via new `SQLiteStore` methods. Post candidates to the ops channel (or a dedicated review channel) with approve/reject buttons modelled on `ListingActionButton`.
- Approval cannot "activate" a source by itself, because activation still needs a scraper class. *Recommendation:* approval moves a candidate to "approved, needs adapter"; activation stays a code change + `sources.yaml` entry, which keeps the human gate and the compliance stance intact.
- Risks: search-API cost/quota needs a hard cap; candidate notifications could flood the ops channel; discovery must never write to `sources.yaml`.

**Web dashboard / API.**
- Smallest: a read-only FastAPI (or even stdlib) app in the **same process**, started from `on_ready` with uvicorn in a thread or as an asyncio server on the bot's loop, reading the same `SQLiteStore`. One new port in compose.
- Alternative: second compose service mounting the same volume. Risks: two processes on one SQLite file (WAL allows concurrent readers and one writer; writes from both would contend and `busy_timeout` is not set, so `database is locked` errors are possible); relative paths need `WORKDIR /app` in both; Portainer stack grows to two services.
- Auth is unsolved: the homelab has no auth layer described. *Recommendation:* read-only first, behind the LAN or a reverse proxy with auth, before any write actions or applicant data.

**Canonical listing / history layer (Phase 5).**
- Add alongside, don't rewrite: an `listing_observations` table written from `upsert_listing` (one row per change event, keyed on `ref()`), then a `properties` table plus `property_links(ref → property_id, confidence)` populated by a separate matcher pass after each cycle. Dispatch keeps working on `listings` unchanged; cross-source suppression can be added later as an opt-in filter in `dispatch.find_matches`.
- Needs postcode/house number as real columns (today in `raw_features`, and not every source has them).
- Risks: touching `dedupe_key` or `upsert_listing` semantics breaks §8.3-8.4; nationwide matching needs `municipalities.yaml` to grow from 50 to ~342 municipalities, which breaks the 100-option `CitiesView` (`checks.py:55`) and needs a different picker (province first, or region/priority presets).

**Application automation (Phase 6).**
- Natural seed: the existing **Applied** button and `listing_marks`. An `applications` + `application_events` table can start as a richer manual tracker (status, date, notes) before any automation.
- Browser automation (Playwright) does not fit the current image or the worker-thread model; *recommendation:* a separate optional service, introduced only for a specific, reviewed portal.
- Risks: storing identity documents and portal sessions on a homelab SQLite volume with no encryption or backups; the bot has no notion of secrets beyond `.env`.

**Cross-cutting risks**
- `REGISTRY_FILE` and `MUNICIPALITIES_FILE` are relative; any new process must run from `/app` (or these must become absolute/`__file__`-relative).
- Everything runs through one `asyncio.Lock` and one sequential source loop; a long discovery or crawl must not take that lock.
- Every Git push to `main` redeploys and restarts the production bot.

---

## 10. Surprises, bugs and tech debt

1. **`auto_disable_on_block` does nothing.** `SourceHealthTracker` is created fresh in every `run_all_sources` call (`runner.py:81`) and each source runs once per cycle, so `consecutive_blocks` never reaches `block_threshold=2` (`source_health.py:20,36`). State is always `DEGRADED`, "action=disable-suggested" is never written, and no source is ever disabled automatically. The `[SOURCE_BLOCKED]` message always says `DEGRADED`.
2. **Wobeco only sees 10 listings, pre-filtered.** The URL hardcodes `pageSize=10&pageNumber=0` and Appartement / ≥1 bedroom / ≥40 m² / ≤ €1150 (`wobeco.py:9`). Profiles with other budgets or types silently miss Wobeco homes; anything past the first 10 is never seen. Also has no tests.
3. **Vesteda reads one page of 200** (`vesteda.py:28-29`). If the national offer exceeds 200, the rest is dropped silently.
4. **Disappeared listings stay `is_available = 1`.** Only the staleness window hides them; `/listings status:all` and any future dashboard would show them as available.
5. **Unbounded growth:** `source_runs` gets a `skipped` row for every non-SCRAPE source every cycle (`runner.py:99`): 7 sources × 144 cycles/day ≈ 1,000 rows/day, never pruned. `get_failure_streaks` (`sqlite_store.py:279`) scans the whole table each cycle with no index on `source_site`. `listings` is never pruned either.
6. **No `busy_timeout`** on SQLite connections (`sqlite_store.py:39`). Fine with one writer; a second writing process would hit `database is locked` immediately.
7. **`Settings.max_workers` is unused** (only defined in `config.py`); sources run strictly sequentially.
8. **`--once` flag is decorative** in `src/main.py:62`; the CLI always runs a cycle unless `--listings`.
9. **`municipalities.yaml` covers Zuid-Holland only** (50 entries). Listings from national sources outside it get `municipality = None`, so they can never match, and the city picker caps at 100 options.
10. **Handoff vs. reality:** handoff assumes 5 sources incl. working Huurwoningen; reality is 7 active SCRAPE sources, Huurwoningen unimplemented, Vb&t blocked. Handoff geography priority is Den Haag + Rotterdam; current defaults are Den Haag/Delft only, though Rotterdam is in the YAML.
