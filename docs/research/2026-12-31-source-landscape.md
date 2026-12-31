# Source landscape for the Delft / The Hague area (research, 2026-12-31)

Method and limits. Web search (US-only, thin index) plus at most 2 polite requests per site (UA `huur-research/1.0 (personal rental aggregator research; low-rate)`, 3-4 s apart). No logins, no forms, no bypass. Pararius and Huurwoningen help pages returned 403 to WebFetch and were not retried. "checked: 2026-12-31 status N" means I fetched it myself that day. Anything marked UNVERIFIED comes from memory or secondary pages and needs a check before building. Terms-of-use pages were NOT read for most sites (only robots.txt), so a terms check is still a to-do per source.

Already covered elsewhere in the repo: Rotsvast, Interhouse, 123Wonen (design: docs/superpowers/specs/2026-12-31-open-agency-sources-design.md).

## A. Source inventory

### A1. Facts checked today

| Provider | Listing overview | robots.txt | Plain request result | How data arrives | Count seen |
|---|---|---|---|---|---|
| Rotsvast | https://www.rotsvast.nl/wonen/ (design doc) | allows; only /search/, /?s= disallowed (checked: 2026-12-31 status 200) | 200; page mentions Realworks and a captcha script string (checked: 2026-12-31, `/huurwoningen/` is 404, so use `/wonen/`) | server-rendered cards; Yoast sitemap https://www.rotsvast.nl/sitemap_index.xml | national |
| Interhouse | https://interhouse.nl/aanbod/?offer=huur | allows (disallows plugins, wp-admin, /login/) (checked: 2026-12-31 status 200) | 200, WordPress, plugins `ysd-mapi`, `ysd-interhouse-importer`, `card-builder-plugin` | WP AJAX via admin-ajax.php; sitemaps only for posts/pages/offices/buildings, none for objects | ~39 cards |
| 123Wonen | https://www.123wonen.nl/huurwoningen/in/den-haag | `Disallow: /ZoLiveFF-System/`, rest allowed (status 200) | 200, 88 KB | server-rendered cards; sitemap https://www.123wonen.nl/services/google/xml.sitemap lists city pages (`/huurwoningen/in/{city}`, Den Haag, Delft; `/verhuurmakelaar-zoetermeer`) but NO object URLs | ~28 cards |
| Expat Rentals Holland | https://www.expatrentalsholland.com/ | IDENTICAL robots to 123Wonen (`/ZoLiveFF-System/`, same sitemap path) (checked: 2026-12-31 status 200). `/rental-properties` is 404, real path not found | 200 homepage not examined further | same CMS ("ZoLiveFF") as 123Wonen, so one adapter likely covers both | unknown |
| Woonnet Haaglanden (regional corporations, incl. Haag Wonen, Staedion, Vestia, Vidomes, Woonbron...) | https://www.woonnet-haaglanden.nl/aanbod/nu-te-huur/te-huur | TYPO3 robots: disallows `/*?id=*`, `/*&id=*`, `?type=98`, /typo3/, uploads PDFs; the aanbod path itself is NOT disallowed (checked: 2026-12-31 status 200) | 200, 167 KB, but WebFetch saw NO listing cards in the HTML: list is client-rendered. Responding requires registration | sitemap.xml has only `pages` and `news` sub-sitemaps, no objects (checked: 2026-12-31 status 200). No JSON endpoint identified (not inspected: would need the page's JS; do not guess) | n/a |
| DUWO (student housing) | https://www.duwo.nl | same TYPO3 robots as Woonnet (checked: 2026-12-31 status 200) | not fetched | not examined | - |
| Haag Wonen | https://haagwonen.nl/ | `Disallow:` empty, Yoast sitemap (checked: 2026-12-31 status 200 after a 301 from www) | 200, WordPress; no listing data on home | rentals go through Woonnet Haaglanden | - |
| Staedion | https://www.staedion.nl | allows (Drupal-style robots) (status 200) | `/woning-zoeken` 404; real path not found | via Woonnet Haaglanden; middenhuur/free-sector projects exist (e.g. Maestro, Den Haag, secondary source only: Funda listing seen in search) | - |
| Vidomes | https://www.vidomes.nl | `Disallow: /umbraco/`; sitemap https://www.vidomes.nl/sitemap.xml (status 200) | `/woning-zoeken` 404 | not examined | - |
| Woonbron | https://www.woonbron.nl | robots request returned 301 (not followed to a conclusion) | - | - | - |
| Vastgoed Nederland (aggregator of verhuurmakelaars) | https://www.vastgoednederland.nl/huurwoningen/delft (also aanbod.vastgoednederland.nl) | allows `/huurwoningen`; disallows /api/, /aanbod/zoeken, /*uitgebreid-zoeken, /*/print (checked: 2026-12-31 status 200) | 200; "13 huurwoningen gevonden" for Delft; 11 of them Verra Makelaars, 1 Van Leerdam Makelaardij, 1 Real Estate RO. Den Haag slug `/huurwoningen/den-haag` returned "0 found" (slug or area naming differs; needs a look) | cards in page (WebFetch could not tell SSR vs JS); URL `/huurwoningen/{city}/woning-{id}-{slug}`; sitemap index only has pages + news | 13 Delft |
| Codomo / Holland2Stay | https://codomo.eu/homes/nl/en (holland2stay.com now redirects here) | `Allow: /` for `*`; Content-Signal `search=yes, ai-train=no`; named AI crawlers (ClaudeBot etc.) disallowed. Fine for a plain scraper, but check intent against `ai-train=no` (checked: 2026-12-31 status 200) | 200, 1 MB Next.js page (`_next/static`), a captcha string present in HTML | Next.js; listing data probably via an internal API: not inspected | - |
| Vesteda | https://www.vesteda.com | `User-agent: *` and sitemap only (already scraped) | | | |
| Amvest | https://amvest.nl | allows (WP) | they do not rent out themselves; "real estate managers and estate agents" do (secondary: https://www.amvest.nl/en/?p=4467) | skip | - |
| MVGM family | already done (ikwilhuren, bpd_woningfonds). Same platform likely used by other MVGM-managed investor brands UNVERIFIED | | | | |

### A2. Providers from memory / secondary sources (UNVERIFIED, not requested)
- Bouwinvest: 153 mid-rent homes at De Terp, Rijswijk (secondary: search result, not a primary page). Rental is via managers, no own aanbod page found.
- Heimstaden: a third-party aggregator counts ~6 homes incl. Den Haag (https://uprent.nl/agencies/3dkemcaqxul5ehgzpdp0/Heimstaden, Jan 2026). Tiny.
- Greystar/ABP: 560 mid-income homes planned around Den Haag stations (https://www.greystar.com/business/about-greystar/newsroom/abp-and-greystar-invest-in-560-mid-income-homes-in-the-hague). New-build leasing, worth watching, check when they open.
- Altera, Syntrus, Patrizia, Hoorne: no target-area aanbod found. Not worth effort now.
- Verra: its own site 403s us (CLAUDE.md). Verra's rental page says it takes new requests only from expats and business relations (https://verra.nl/en/services/renting). BUT Vastgoed Nederland carries 11 Verra Delft listings openly, so Verra stock may be reachable through that aggregator without touching verra.nl. Check VN's terms first.
- Other agencies seen only as names: beHome Delft, Oude Delft Makelaardij (Pararius agencies, https://pararius.com/real-estate-agents/delft/for-rent), BizStay (furnished, Den Haag/Delft, via Pararius), HouseAnywhere (aggregator, walled-ish, https://housinganywhere.com/nl/s/Delft--Nederland/appartement-te-huur not fetched), HouseHunting (https://househunting.nl/, WordPress/Elementor/WooCommerce, robots.txt 404 = no restrictions stated; Randstad stock, UNVERIFIED listing structure).
- Student housing: DUWO (Delft, TYPO3, robots above), Kamernet (walled).

## B. Shared platforms

Evidence is thin: I could only fingerprint a few sites. The ranking is therefore by evidence, not by a full census.

| Rank | Platform | How to recognise | Target-area users confirmed | Verdict |
|---|---|---|---|---|
| 1 | "ZoLiveFF" CMS (123Wonen family) | robots `Disallow: /ZoLiveFF-System/`, sitemap at `/services/google/xml.sitemap`, city URLs `/huurwoningen/in/{city}` | 123Wonen, Expat Rentals Holland (both checked 2026-12-31). Likely more Dutch agency sites by the same vendor: UNVERIFIED | One adapter, 2 confirmed sites (expat stock of the same group, probably overlapping). Cheap add after 123Wonen |
| 2 | MVGM platform | existing `sites/mvgm.py` | ikwilhuren, bpd_woningfonds (done) | Done. Look for other MVGM-run brands |
| 3 | Vastgoed Nederland aggregator | `/huurwoningen/{city}/woning-{id}-{slug}`, CloudFront images | feeds Verra (blocked directly), Van Leerdam, Real Estate RO and others | Single site that unlocks several agencies; highest unknown upside |
| 4 | WordPress with agency plugins (Interhouse `ysd-*`; Rotsvast: Yoast + Realworks references) | `wp-content/plugins/ysd-*` | Interhouse (design done) | Per-site |
| 5 | Realworks-fed sites | the string "Realworks" in the page (Rotsvast); vendor says ~80% of Dutch agents use it (https://relocate.me/company/realworks, secondary) | Rotsvast | Realworks is a back-office, NOT a uniform site front end; no shared markup guaranteed. Do not plan a generic Realworks adapter |
| 6 | Kolibri, Skarabee, OGonline, Mopsus, Tiara, Pyber, Move/Yourhouse | UNVERIFIED | none confirmed in the area | I found no evidence for any of these among the target agencies. Not ranked. Needs a crawl of agency homepages (Pararius agency list per city) to fingerprint |
| 7 | TYPO3 regional/student sites | `/typo3/`, `/typo3temp/` in robots | Woonnet Haaglanden, DUWO | Same CMS, but not a listing platform |
| 8 | Next.js SPA (Codomo) | `_next/static` | Codomo | one-off |

## C. Portal email alerts (input for ingestion design)

Only public statements found; sender addresses and email field layouts are NOT documented publicly. Best plan: sign up with a dedicated mailbox, save real example emails as fixtures, and derive parsers from them (the user's own alerts, own account).

| Portal | Alert options found | Source | Unknown |
|---|---|---|---|
| Funda | account, up to 5 saved searches (claim from search summary), daily update by email or app push | https://www.funda.nl/zoekbetervindmeer/ (search result, not fetched) | instant option, sender, fields |
| Pararius | free: daily email when new matches appear. Pararius+ (paid, ~EUR 29.95/month after a trial, price unverified): "direct" frequency, mailed immediately; email has options to edit/delete the search | https://www.pararius.com/info/pararius-plus (search snippet; page itself 403 to WebFetch) | sender, fields |
| Huurwoningen.nl | alerts exist; message carries a "one-click apply" button; covers its own listings only | https://www.huurwoningen.nl/en/content/hoe-reageren-op-huurwoning/ (snippet), https://www.nlcompass.com/guides/rental-alert-tools-netherlands (fetched) | frequency, sender |
| Kamernet | premium needed to react; notifications are for messages; saved-search alert timing not confirmed | https://kamernet.nl/en/about-us (snippet) | everything |
| Verra | no alert feature found; takes requests only from expats/business | https://verra.nl/en/services/renting | alerts probably do not exist |
| Vb&t | free "zoekprofiel" registration: automated mails with matching rental offers; inactive accounts deleted after 6 months; only trust @vbtverhuurmakelaars.nl or @vbtgroep.nl senders; inventory published only on their sites and Funda | https://vbtverhuurmakelaars.nl/en/inschrijven, https://vbtverhuurmakelaars.nl/en/nieuws/important-notice-protect-yourself-from-fraudulent-emails | cadence, fields |

Design hints: ingest by IMAP on a dedicated mailbox; validate sender domain + DKIM (phishing warning from Vb&t is real); parse the listing URL and de-dupe against the source's own ids; treat the email as a trigger and do NOT fetch the walled detail page automatically.

## D. Open data / feeds

- Woonnet Haaglanden: no feed or sitemap of objects (sitemap = pages + news). The aanbod page is not disallowed by robots but renders client-side, and reacting needs registration. Terms/disclaimer not read. Treat as ALERT_INGEST until someone inspects what the page's own JS calls and reads the terms. (checked: 2026-12-31 status 200)
- 123Wonen / Expat Rentals sitemap: pages only, no objects.
- Vastgoed Nederland sitemap: pages + news only.
- Rotsvast: page text mentions `https://www.rotsvast.nl/api` (from the repo's recon); not probed.
- No RSS feeds or landlord XML/JSON feeds were found. Municipality new-build lists (Den Haag, Delft, Zoetermeer) were not checked; search returned only policy documents (e.g. https://www.denhaag.nl/pers/meer-betaalbare-en-duurzame-woningen-in-den-haag/).

## Ranked: next sources to add

Value = expected target-area listings x ease x allowed.

| # | Source | Why | Ease | Allowed | Open items |
|---|---|---|---|---|---|
| 1 | Vastgoed Nederland (/huurwoningen/{city}) | multi-agency incl. Verra stock (11 of 13 in Delft) which we cannot get otherwise; robots allow | medium: confirm SSR vs JS, Den Haag slug | robots yes; terms unread | read terms; find the working city slugs for Den Haag, Rijswijk, Zoetermeer, Voorburg |
| 2 | Expat Rentals Holland (same CMS as 123Wonen) | reuse of 123Wonen adapter | easy once 123Wonen exists | robots yes | find the real listing path |
| 3 | Codomo / Holland2Stay | large professional furnished operator, Delft/Den Haag stock likely | medium (Next.js, probably internal API) | robots allow `*`; `ai-train=no` signal, we are not training | inspect page data; read terms |
| 4 | Woonnet Haaglanden (middenhuur/free sector of corporations) | biggest regional supply (social + mid-rent) | hard: client-rendered, registration required to react | robots do not disallow the page; terms unread | read terms; inspect JS calls; may stay email-alert only |
| 5 | HouseHunting.nl | Randstad rental agency | unknown | no robots restrictions (404) | check listing structure and terms |
| 6 | Greystar / ABP mid-rent Den Haag (when open) | 560 homes planned | wait | n/a | monitor |

Low value or blocked: Amvest (does not rent itself), Heimstaden (~6 homes), Altera/Syntrus/Patrizia/Hoorne (nothing found), Verra direct (403), DUWO (student, TYPO3, not examined).

## Ranked: platform adapters

| # | Adapter | Unlocks | Confidence |
|---|---|---|---|
| 1 | Vastgoed Nederland aggregator | Verra, Van Leerdam, Real Estate RO, others (agency count unverified) | medium |
| 2 | ZoLiveFF (123Wonen base) | 123Wonen + Expat Rentals Holland | medium |
| 3 | MVGM (exists) | ikwilhuren, bpd_woningfonds | done |
| 4 | none credible for Kolibri/Skarabee/OGonline/Mopsus/Tiara/Pyber/Move | not observed in the area | needs a homepage fingerprint sweep of the Pararius agency lists for Delft and Den Haag (https://pararius.com/real-estate-agents/delft/for-rent), then re-rank |

## Suggested follow-ups (each within the polite limits)
1. Read terms of use for Vastgoed Nederland, Codomo, Woonnet Haaglanden, 123Wonen.
2. One request each to find: Expat Rentals listing path; VN city slugs; Codomo's data endpoint.
3. Fingerprint 10-15 agency sites (from public agency directories) to settle section B.
4. Sign up for portal alerts on a dedicated mailbox and keep sample emails as fixtures.
