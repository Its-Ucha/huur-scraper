# Gentle scraping and quick fixes: design

Status: draft, waiting for the user's approval.

## Why

The rental market here is very competitive, so the bot needs to see as many listings as it can, every day. Being blocked costs listings (Vb&t is already lost to an IP block), and being blocked is mostly caused by how often and how hard we hit a site. This work makes the scraper see more where it was missing listings (Wobeco), and ask less of every site so blocks get rarer. It also fixes the broken auto-disable and the unbounded run log.

## Goals

- Wobeco: see all of its for-rent homes, not the first 10 of a pre-filtered set.
- Fewer requests per site per day, with no loss of new listings.
- React to blocks the way the site asks: slow down on 429, stop on a repeated 403.
- `source_runs` stops growing without bound.

## Non-goals

- Alert intake (reading the sites' own email alerts) for blocked sites such as Vb&t. That is its own plan.
- New sources, nationwide coverage, history or cross-source dedupe.
- Any change to matching, profiles or the apply feature.

## Anti-goals

These would make it a failure even if it worked:

- **Any evasion:** rotating IPs or proxies, faked browser identities, human-like behaviour simulation, CAPTCHA or Cloudflare bypass, retrying a site that refused us. The project rule stands: if a site blocks us or is unstable, it moves to `ALERT_INGEST`, and no evasion is added.
- Missing a new listing because we read less.
- A source that is off with nobody told.

## Decisions by the user

| Topic | Decision |
|---|---|
| Block handling | **C.** A 429 means "slow down": cool down and resume by itself. Two 403s in a row mean "no": stop the source, post `[SOURCE_DISABLED]`, and keep it off until someone switches it back on. |
| Scope | Include all four gentler-scraping measures: no retry on 403 and respect `Retry-After`; stop paging early; ask "anything new?" with conditional requests where a site supports them; quiet nights. |
| Night | From 00:00 to 06:00, scrape each source at most **every 2 hours**. |

## Approaches considered for block handling

- **A, hard stop on any block.** This is the safest for the site. But a short rate-limit spell would turn a source off until someone noticed.
- **B, cool-down on any block.** Sources come back by themselves. But it keeps knocking on a site that said "forbidden".
- **C, split by status code (chosen).** It follows what each code means: 429 asks us to wait, 403 refuses access.

## Design

### 1. Block handling (option C)

- `SourceBlockedError` carries the status code (403 or 429) and the parsed `Retry-After` in seconds, if present. The header can be in seconds or an HTTP date.
- **No retries inside a run on 403 or 429.** Today `request_with_backoff` retries both after a sleep. Now the first 403 or 429 ends the source's run straight away. Retries on 5xx and transport errors stay as they are.
- **On a 429**, the runner stores `source_cooldown_until:<name>` in `bot_state`. The wait is the `Retry-After` value, clamped between 15 minutes and 24 hours. Without that header it is 1 hour, doubling with each consecutive 429 up to 24 hours. The consecutive count comes from the source's failure streak in `source_runs`. Until that time the source is skipped and shows as `cooling down until HH:MM` in the run summary and `/status`. Like the interval skip, this writes no `source_runs` row. The first 429 of a streak posts `[SOURCE_BLOCKED] <name> - rate limited, cooling down until HH:MM`.
- **On a 403**, if the policy has `auto_disable_on_block: true` and the source's streak now holds two consecutive 403 runs, the runner does three things:
  - sets `source_disabled:<name>` to `1` in `bot_state`;
  - writes the `blocked` row with `action=disabled`;
  - posts `[SOURCE_DISABLED] <name> after two 403s; re-enable with /source-enable`.

  A first 403 still posts `[SOURCE_BLOCKED]` as today. With `auto_disable_on_block: false`, 403s are only recorded, and the source keeps its normal interval.
- **A disabled source** is skipped every cycle, including manual `/scrape`. It shows as `disabled (403)` in `/status` and writes no rows.
- **`/source-enable source:<name>`** is a new command for control users. It clears `source_disabled:<name>` and `source_cooldown_until:<name>` and confirms. An unknown source gets a reply listing the known ones.
- `SourceHealthTracker`, which is rebuilt every cycle and so never worked, is removed. Its users switch to the streak-based logic above.

### 2. Stop paging early

- This applies to paged, newest-first sources. Today that is IkWilhuren (3 pages) only; Wobeco isn't sorted newest-first (see the settled points).
- The runner gives each scraper the set of listing ids it already stores for that source, as `known_ids`.
- A paged scraper stops after the first page that has no id outside `known_ids`.
- **Safety net:** each source still does a full read (all its pages, up to its cap) when its last full read is more than 6 hours old. The last full read is kept in `bot_state` as `source_full_read_at:<name>`. This catches listings that were edited or re-sorted onto later pages.
- Single-request sources (THRE, Vesteda, NRW, Verra) are unchanged.

### 3. Conditional requests

- `BaseScraper` keeps `ETag` and `Last-Modified` per request URL in `bot_state`, and sends `If-None-Match` / `If-Modified-Since` on the next request.
- A `304` response means nothing changed. The source's run is recorded as `ok` with `listings=0,changed=0,not_modified=1`, and no listings are touched.
- This is turned on per source with `conditional: true` in `sources.yaml`, and only for sources whose server was seen to support it.
- The implementer checks each SCRAPE source once, with one ordinary request, and enables it only where the server returns a validator **and** answers a repeat request with 304.
- Sources that don't support it stay as they are. Most JSON APIs likely won't.

### 4. Quiet nights

- From 00:00 to 06:00 Europe/Amsterdam time, a source's effective minimum interval is `max(min_interval_seconds, 7200)`.
- The scheduler loop still ticks every `SCRAPE_INTERVAL_MINUTES`. The runner just finds sources not yet due, the same way it handles `min_interval_seconds` today, including `INTERVAL_GRACE`.
- This applies to manual `/scrape` too, because the interval protects the site.
- The window is set in code with `QUIET_START = 0`, `QUIET_END = 6` and `QUIET_MIN_INTERVAL = 7200`. These are not new env variables.
- The Docker image is `python:3.12-slim`, which has no tz database, so `tzdata` is added to `requirements.txt` for `zoneinfo`.

### 5. Wobeco

- Drop the hardcoded filters for property type, bedrooms, area and price. Keep `division=property`, `forrent=1` and the label filter.
- Request `pageSize=100` and follow `page.totalPages`, always reading in full, with a cap of 5 pages.
- Skip non-homes: parking, garage and storage (`Parkeergelegenheid`, `Garage`, `Berging`, and any type containing "parkeer").
- Add `tests/test_wobeco.py`: a parser test on a fixture dict, a pagination test with `fetch_json` patched, and a test that skips parking.
- Recon done on 2026-12-31 with one request: 51 for-rent items on 1 page at `pageSize=100`. 50 were apartments and 1 was parking. Cities: Den Haag, Leiden, Amsterdam, Leidschendam and Naaldwijk. Prices: €870–3,950 for the homes.

### 6. `source_runs` growth

- **`skipped` rows** (non-SCRAPE sources) are written only when that source's latest row is not already the same `skipped` row with the same details.
- **Index:** `CREATE INDEX IF NOT EXISTS idx_source_runs_site_id ON source_runs(source_site, id)`, added inline in `_init_db`.
- **Pruning:** once a day, delete rows older than 30 days, but never a source's latest row or its latest row that wasn't a failure. This keeps `/status`, `get_last_attempts` and the failure streaks correct. The daily check runs at the start of a scrape cycle in the runner (in the worker thread, so the database work stays off the event loop), and uses a `bot_state` key `source_runs_pruned_at`.

### Vesteda

No change. A probe on 2026-12-31 showed the API returns every object (410) in one response, so `pageSize=200` doesn't truncate anything.

## Constraints

- Keep request rates low. No new parallelism: sources stay sequential.
- `bot_state` holds all new per-source state, with keys prefixed by the source name. There are no new tables.
- Every new skip reason appears in the run summary and `/status`, so nothing is off silently.
- Ops messages fire on state changes only, as today.

## Settled after the builder check (Claude's calls)

1. **Listings must stay "current" when a run reads less.**
   - Dispatch only alerts available listings whose `last_seen_at` is inside the stale window. Nothing marks a listing unavailable when it disappears; it simply ages out.
   - So when a run stops early or gets a `304`, the store bumps `last_seen_at` to now for that source's available listings that were seen at or after the source's last full read. This is a new method, `touch_listings(source, since)`.
   - Cost: a listing that went off the market on an unread page can stay "current" for up to 6 hours, until the next full read.
   - `stale_window` also counts the night interval: `slowest_source_seconds` becomes `max(slowest, QUIET_MIN_INTERVAL)`, so listings don't drop out overnight.
2. **Wobeco always reads in full.** Its API sorts by `ranking`, not newest first, so stopping early isn't safe there. It follows `totalPages` (today 1) with a cap of 5. Stopping early applies to IkWilhuren only.
3. **Counting blocks.**
   - The `blocked` row's `details` starts with `blocked: status=403` or `blocked: status=429`, and the runner reads it from there. The schema doesn't change.
   - "Two 403s in a row" means the two most recent runs of the source are both 403 rows. Anything else in between (a 429, an `error`, an `ok`, or a `304` run recorded as `ok`) breaks the run of 403s. Consecutive 429s are counted the same way for the cool-down doubling.
   - `/source-enable` stores `source_enabled_at:<name>`. Only runs after that time count, so a source that was just enabled needs two fresh 403s before it is disabled again.
4. **Disable and cool-down apply everywhere:** the scheduled cycle, `/scrape sources:x`, and the CLI `--sources x`. The CLI's `record=False` only affects dispatch.
5. **The 6-hour full read applies only to paged sources** (IkWilhuren). `source_full_read_at` is written after every full read of any source, because it marks which listings a later short run or `304` should keep current.
6. **Conditional requests only for single-request sources.** Paged sources use stopping early instead, so a `304` always means the whole source is unchanged. A source reading its only URL with a validator records `not_modified=1`.
7. **Night interval timing.** The effective interval comes from the current time. Example: the last run is at 05:50, and from 06:00 the normal interval applies again, so the source can run as soon as that has passed. The last attempt counts `ok`, `blocked` and `error` runs, as `get_last_attempts` does today.
8. **Smaller points.**
   - `/source-enable` uses the existing control-user check.
   - Every source already has `auto_disable_on_block: true`.
   - Pruning keeps each source's latest row whose status is not `blocked` or `error`, which is the same "last good" rule `get_failure_streaks` uses.

## Left to the builder

- How `known_ids` and the conditional-request validators reach the scrapers: a constructor argument or an attribute the runner sets.
- The exact wording in `/status` and the run summary, within the texts above.
- Which sources get `conditional: true`, from the recon.
