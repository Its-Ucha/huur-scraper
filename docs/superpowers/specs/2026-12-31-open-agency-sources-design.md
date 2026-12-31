# Open agency sources: Rotsvast, Interhouse, 123Wonen (short design)

Date: 2026-12-31
Phase: "more sources", part 1 of 2. Part 2 (reading email alerts from Funda, Pararius, Huurwoningen, Verra and Vb&t) is a separate design.

## Intent

The rental market is very competitive, so the user wants more homes to show up, and faster. Three agencies that were only placeholders in `sources.yaml` turn out to be open. They get scrapers built the same polite way as the current sources.

## Recon (2026-12-31)

Requests were sent with the project User-Agent `huur-scraper/0.1`, a few per site, several seconds apart.

| Site | Overview page | robots.txt | What the page holds |
|---|---|---|---|
| Rotsvast | `https://www.rotsvast.nl/wonen/` (200) | allows it | Server-rendered object cards (`/wonen/object/<slug>/`), paged `/wonen/page/N/`, national list. The page also mentions an `api` URL (`https://www.rotsvast.nl/api`). |
| Interhouse | `https://interhouse.nl/aanbod/?offer=huur` (200) | allows it | WordPress. About 39 card elements, filters posted to `wp-admin/admin-ajax.php`. |
| 123Wonen | `https://www.123wonen.nl/huurwoningen/in/den-haag` (200) | allows it | A city page with about 28 card elements. Some data may load from `assets/json/`. |

Blocked, and out of this design: Funda (bot check page), Pararius and Huurwoningen (Cloudflare challenge), Verra and Vb&t (403).

## Goals

- Add three `SCRAPE` sources: `rotsvast`, `interhouse` and `123wonen`. Their listings flow through the existing storage, matching and alerts unchanged.
- Each follows the gentle-scraping rules already in place: the honest User-Agent, `request_with_backoff`/`fetch_*`, no retry on 403/429, the night interval, and auto-disable after two 403s.

## Non-goals

- Applying on these sites. Apply adapters are added later, one site at a time.
- Detail-page fetching. Overview cards only, unless a needed field (price, area or city) is missing from the cards. Then the builder may fetch details for new IDs only, at most 10 per run.
- Funda, Pararius, Huurwoningen, Verra and Vb&t (part 2).

## Anti-goals

- Any evasion: browser impersonation, header spoofing, proxies, or challenge solving.
- Hammering a national list. Paged sources stop early.

## Approaches (picked in conversation)

1. **Scrape the open agency sites now** (picked, as part 1).
2. **Read email alerts from the walled portals** (picked, as part 2, its own design).
3. **Automatic discovery of new sites with search APIs** (later, after the dashboard).

## Design

- **One scraper per site** in `src/scrapers/sites/`, registered in `SOURCE_FACTORIES`. Each gets a policy entry: `mode: SCRAPE`, `min_interval_seconds: 1200`, `max_retries: 2`, `auto_disable_on_block: true`.
- **Data route per site (builder's call, from recon):** prefer a JSON endpoint the site's own page uses. Otherwise parse the server-rendered cards with BeautifulSoup, as the MVGM sources do. Never use a route that needs a login, a token from a challenge, or anything robots.txt disallows.
- **Area:**
  - Rotsvast and Interhouse list nationally. Use the site's own city filter for the scope's municipalities if it has one in the URL or request. Otherwise read newest-first with `stops_early = True` and `max_pages = 3`, like IkWilhuren.
  - 123Wonen has city pages, so it reads one page per scope municipality, at most 5 per run.
- **Normalisation** follows the CLAUDE.md conventions:
  - `rent_price` is the base rent;
  - service costs go in `raw_features`;
  - `bedrooms` stays `None` unless the site states it;
  - statuses go through `map_status_to_available`;
  - new place spellings go in `municipalities.yaml`;
  - parking, storage and garage objects are skipped, as for Wobeco.
- **Tests:** a parser test per site from saved fixture HTML or JSON. Also a paging or stop-early test where it applies, written in the style of `tests/test_vbent.py` and `tests/test_mvgm.py`.
- **Live check:** one `python -m src.main --once --sources <name>` per site, before enabling it in the deployed config.
- **Terms check:** recon reads each site's terms of use for a ban on automated collection. If one bans it, the builder reports that before the source is turned on, and the user decides, as with IkWilhuren.

## Left to the builder

The exact endpoint or selectors, field mapping, page sizes within the limits above, and fixture contents.

## Success

All three appear in `/status` as `ok` with a non-zero listing count on the server. Matching listings from them show up in profile channels.
