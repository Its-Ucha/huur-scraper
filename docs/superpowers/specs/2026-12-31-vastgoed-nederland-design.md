# Vastgoed Nederland source — short design

**Why:** Vastgoed Nederland (vastgoednederland.nl) collects rental listings from many agencies, including Verra (whose own site 403s the scraper), Van Leerdam, Real Estate RO and others. One polite scraper adds several agencies' stock for the user's area.

**Approved by the user (2026-12-31):** build it on a private-use basis. The disclaimer (https://www.vastgoednederland.nl/disclaimer) allows "one copy ... for own, non-commercial use" and forbids other copying or use without written permission. Private use by the user and their brother arguably fits; before any paid or public use, the source must be switched off or permission asked. robots.txt allows `/huurwoningen/...` (it disallows `/api/`, `/aanbod/zoeken`, `/*uitgebreid-zoeken`, `/*/zoeken/autocomplete*`, `/*/print`, login pages).

**Approaches considered:**
1. City pages with newest-first sort and paging, cities rotated like 123Wonen (chosen): server-rendered cards, one site, polite request counts.
2. One page per city, no paging (as 123Wonen): misses Den Haag's backlog (81 homes over 5 pages).
3. The `/api/` the page script may use: disallowed by robots.txt.

**Design:**
- Source `vastgoed_nederland`, policy SCRAPE 1200/2/true.
- `/huurwoningen/<slug>?o=datum_aanmelding&d=desc` (newest first), `&p=N` for later pages; about 17 `a.propertyLink` cards per page.
- City slugs and 20-minute rotation (max 5 per run) are shared with 123Wonen; Den Haag is `s-gravenhage`.
- Paged like the other `stops_early` sources: a normal run stops a city at the first page with nothing new (max 3 pages); the 6-hourly full read reads every slug in scope (no rotation) and all of each city's pages up to 8.
- Card data: ID from `woning-<digits>`, street, city as shown, price (`€ 2.150,- p/m`), area, label (Nieuw / Onder optie ...), broker and energy label into `raw_features`.
- Duplicates with Rotsvast and other sources (the same home under two sources) are left for the history/dedupe phase.

**Left to the builder:** working slugs for the other places (recon), the empty-city marker, skip and sale rules within the project's normalisation conventions.
