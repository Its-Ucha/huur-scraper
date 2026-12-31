# How Dutch rental-alert services get their listings, and what we can learn

Date: 2026-12-31. Method: public web pages and search only. No scrapers run, no sign-ups, no personal data sent. Pararius and uprent.com returned 403 to automated fetch; we did not try to get around that, so those pages are known only through search snippets.

Marking: **[F]** = stated on the company's own page (still a marketing claim, not verified). **[T]** = third-party statement. **[I]** = inference by me or by reviewers.

## 0. Headline limits of the evidence

- No service publishes how it collects data. Every comparison page says so (e.g. nlcompass: "does not explain how Stekkies gathers listings"). Anything about "scraping" is inference [I] unless noted.
- Nearly all comparisons are written by competitors or affiliates (Findify, RentHunter, Uprent, nlcompass). No independent speed test was found. Speed figures are marketing.
- I found no public job ads, engineering blogs, GitHub repos or conference talks for Stekkies, Rentbird, RentSlam or RentHunter (search returned nothing). The stack is unknown.
- I found no public legal dispute between Funda/Pararius and any alert service.

## 1. Service-by-service

### Stekkies
- Sources: "more than 1000 websites every minute" [F] https://www.stekkies.com/en/how-it-works . No sites named. Mentions "trusted websites that require a paid registration" (opt-in), and "social media platforms for rooms" [F, same page]. Social housing excluded; free-sector only [F].
- Collection: "smart algorithms" scanning continuously [F, same page]. Says it "does not collaborate with estate agents or receive commission for listings" [F] https://www.stekkies.com/en/blog/over-stekkies-de-betrouwbare-woningzoek-tool/ . [I] That implies it fetches public pages rather than receiving agency feeds.
- Speed: "under 30 seconds" [F, same blog]; the comparison behind that is sourced to a Reddit speedtest, not an audit. Not independently measured.
- Apply: no auto-apply; copyable application-letter template, "search buddy" (second person gets alerts), application tracker, up to 4 searches [F how-it-works; T https://www.nlcompass.com/guides/rental-alert-tools-netherlands].
- Price: EUR 29.95 (1 month), 19.95 (2), 16.65 (3), 14-day refund [F].
- Limits: "does not hold exclusive listings" [T nlcompass].

### Rentbird
- Sources: "1,400+" sites scanned every minute, none named [T, citing its own claim: https://findify.nl/articles/best-rental-apps-netherlands-comparison-2025/ ; https://www.nlcompass.com/guides/rental-alert-tools-netherlands]. Third parties say Funda, Pararius, Kamernet, Huurwoningen are covered (search summary of nlcompass, unverified).
- Collection: "search bots" [T nlcompass]. Not detailed.
- Speed: "within 30 seconds" claimed [T nlcompass]; another guide says 5-15 min, no method given (https://www.nlcompass.com/guides/rentbird-vs-huurwoningen-netherlands) . The two sources conflict; neither is a measurement.
- Apply: AI-written reply text to copy; no auto-send. "Rentbird Plus" = human agents, EUR 299 start fee + EUR 1,499 on success [T Findify article].
- Price: EUR 29 / 19.50 / 16.33 per month, 14-day refund [T nlcompass]. Up to 5 searches + 1 buddy.
- WhatsApp alerts [T gist https://gist.github.com/andre-cavalheiro/6ea6f017fcd879ec24923fc2aa2459cd ; RentHunter table says app+WhatsApp].

### RentSlam
- Sources: "1.500+ huurwebsites", named: Funda, Pararius and "websites of local makelaars"; new sources added continuously; you can toggle individual sources [F] https://rentslam.com/ .
- Collection: "we search 24/7". "Some sources allow automatic responses. For others, you send your own message" [F, same]. Founded 2016 [T gist].
- Speed: "within 30 seconds", app + email (+ Telegram per Findify) [F].
- Apply: partial auto-response on some sources, otherwise a message template [F]. (Findify says it is manual; RentHunter says "automatic on some sources". Primary page supports the latter.)
- Price: EUR 29 / 19.50 / 16.33, 14-day refund; "no commission" [F]. Whole NL, up to 4 profiles.

### RentHunter
- Sources: "1100+" incl. "large housing platforms, agency websites, local property sites, student portals, expat housing sites"; names Funda, Huurwoningen, Kamernet, Pararius [F] https://renthunter.nl/ .
- Speed: "checks for new listings every few seconds", alert "within 30 seconds" [F].
- Apply: "one-click apply on Funda, Pararius and more": AI writes message from profile and sends to platforms [F]. Findify says it fills the form and you confirm each, on Essential EUR 34.90/mo; Coach EUR 84.90; free plan = listings only [T Findify]. One source says an earlier "Auto-Apply" plan was dropped in 2026 (search summary; unverified).
- [I] Applying on Funda/Pararius means acting through the user's account on those sites, i.e. automated form submission on sites that disallow it (see section 3).

### Uprent
- Sources: Agent "scans 230+ platforms" [F per search snippet of uprent.nl; uprent.com 403 to us]. Earlier gist describes a Chrome extension plus integrations with "thousands" of realtor sites [T gist].
- Apply: Chrome extension "Auto-apply" opens a hidden tab, completes viewing-request steps, fills fields and message; covers Pararius, Funda, Kamernet (some versions HousingAnywhere); needs free account https://chromewebstore.google.com/detail/uprent-ai-rental-agent/nnjokgfpoecefilcbmcinacgmefmdabl (via search snippet). Agent beta auto-applies [T gist].
- [I] Browser-extension model: runs in the tenant's own logged-in browser, so the portal sees a normal user session, not a server bot. That is the architecture that differs most from server-side scraping.

### Findify
- Sources: platform list "shown in the app", none named on homepage; elsewhere names Funda, Pararius, Kamernet, Vastgoed Nederland plus "hundreds of other sites" [F https://findify.nl/ ; T Findify article]. Claims 690+ cities and per-city monthly volumes (Den Haag ~605/month) [F].
- Speed: "within seconds of going live"; median 3 s listing-to-submission over 7,000+ applications [F, self-reported].
- Apply: saved profile fitted to each platform's form and sent. Basic = one tap (20+ sites); Pro = auto-apply to every match; agency replies shown in app [F]. FAQ "Is auto-apply safe?" shows no answer on the page we fetched.
- Price: Basic EUR 29.99/2 months, Pro 56.99/2 months, 3-day trial [F]; Findify's own comparison says EUR 19.99 / 34.99 per month [T self-published]. Conflicting.

### Huurzone / Huurwoningen.nl / Kamernet / Pararius+ (portals with own alerts)
- Huurzone: "scans estate agents' websites", "over 4500 websites every hour"; "some agents now supply their listings automatically"; some agents restrict full display, so partial listings shown; private sector only; Premium 3 days EUR 3.99 then EUR 29/mo; free tier = daily overview [F] https://www.huurzone.nl/en/faq . This is the clearest public statement of the "scrape agency websites hourly + agent-supplied feeds" hybrid.
- Huurwoningen.nl: own listings placed by agencies/landlords, not an aggregator; premium EUR 29.95 [T nlcompass]. Alerts to premium members (no timing found).
- Pararius: instant alerts only on Pararius+ (paid), free = daily email [T search of https://www.pararius.com/info/parariusplus-en and nlcompass]. Funda: daily email digest or push [T gist].
- Kamernet: no official description of alert timing found; message-sending requires paid account [T gist]. Apify has a third-party Kamernet scraper (https://apify.com/jarvismoney/kamernet-scraper), showing scraping demand exists; not an endorsement.
- HuurAlert, Huurstunt, AnyHouse, Hounder: little reliable public info. AnyHouse = alerts incl. Telegram bot, scans "major Dutch housing sites" [T gist, unsourced there].

### Other markets (all [T] from the gist unless noted)
- DaftRentalBot (Ireland, open source): polls Daft.ie every 30 s, auto-submits with a template.
- Rentsmart (UK, 2024): matching across listing sites, contacts agents for you.
- Germany: gist notes no widely known commercial ImmoScout24 bot; ToS risk. I did not find a named German product with evidence; treat as a gap.
- DIY: Reddit scripts that auto-login and apply; gist says "not commercial products".

## 2. Legal and portal-side facts

- Pararius terms reportedly forbid "screen scraping" with software for commercial purposes and assert database right over listings [T, search summary of https://www.pararius.com/info/terms-of-use ; page itself returned 403, so verify by hand].
- Funda's terms page we could reach contained no scraping clause; the full terms text was not retrievable [F https://fundainbusiness.nl/gebruiksvoorwaarden/funda_nv_gebruiksvoorwaarden_3 ].
- Funda uses bot-mitigation vendors (Imperva/Distil case studies: https://www.imperva.com/resources/2020/01/Imperva_Funda_cs-.pdf , https://www.casestudies.com/company/distil-networks/case-study/funda-customer-case-study). The Imperva PDF text could not be extracted; a search snippet claims it describes court precedent limiting scrapers to one small picture and requiring a link back. Unverified.
- The 2020 Amsterdam appeal ruling (VBO Makelaars v Funda/NVM) was about dominant position, not scraping https://www.onlinemarketplaces.com/articles/funda-to-keep-its-leading-hold-on-the-netherlands-market-with-recent-court-ruling .
- No public takedown, lawsuit or statement by Funda/Pararius against Stekkies, Rentbird, RentSlam, RentHunter, Findify or Uprent was found. A reviewer's view: platforms "tacitly tolerate" them [T gist; inference]. Absence of evidence only.
- Public official feed/API: none found for Funda or Pararius for third parties. Agencies publish to portals through their CRM (Kolibri publishes to Funda via Tiara and to Pararius plus 55+ partners [T https://hackceleration.com/nl/labs/beste/vastgoed-crm]); Realworks exposes an agency-authorised API (Marketplace/API Manager) and Yes-co a 3MCP feed, used by agencies' own websites [T https://wordpress.org/plugins/converzo-makelaar/ ; https://brixxs.com/faq/hoe-kan-ik-een-api-koppeling-maken-met-realworks/]. These are per-agency tokens, so only the agency can grant them.

## 3. Answers

### 3.1 Which source categories carry most volume; what they likely cover that a small aggregator misses
[I] throughout; no service publishes a breakdown.
- Likely bulk: (a) the big portals (Funda, Pararius, Huurwoningen, Kamernet), named by RentSlam, RentHunter, Findify; (b) the long tail of agency websites ("agency websites, local property sites" RentHunter; Huurzone's 4500 agency sites); (c) a few shared back-ends (Vastgoed Nederland, MVGM-type platforms, agency CRM-hosted sites). The "1000-1500 sites" counts are mostly category (b); many are the same listing mirrored on several sites, so unique listings are far fewer than site counts imply.
- What this project would miss (not in our SCRAPE set): Funda, Pararius, Huurwoningen (blocked, planned via email), Kamernet (rooms), Facebook groups and social rooms (Stekkies mentions social-media sources), Vastgoed Nederland aggregator (named by Findify; listings for Delft exist at aanbod.vastgoednederland.nl per search), and Delft/Den Haag agency sites seen on Pararius agent pages: Oude Delft Makelaardij, Van Gulden Makelaardij, Hof van Delft Makelaardij, Björnd Makelaardij, Interhouse, Rots-Vast, Van Weelde Vastgoed, De Verhuurmakelaar (https://www.pararius.com/real-estate-agents/delft/for-rent ; https://www.funda.nl/en/makelaars/delft/8249-hof-van-delft-makelaardij/beoordelingen/verhuur/ ; https://www.iamexpat.nl/node/65219). Verify each site's robots.txt and platform before building; some are already in our design doc.
- Note: Delft/Den Haag coverage is mostly a long-tail agency problem, which is where aggregators differentiate most.

### 3.2 Practices we can adopt within our rules
1. Cover agencies via shared website platforms. One parser per CRM/website platform (as already done for MVGM) unlocks many agencies. Realworks/Kolibri/Yes-co-hosted sites expose similar markup/JSON; identify the platform per agency and reuse (inference from plugin docs above).
2. Use the "check hourly, stop early" model Huurzone describes (hourly scans of agency sites): fits our gentle-scraping design (`stops_early`, conditional GET where supported). Speed matters mainly for hot portals; for agency sites 15-60 min is adequate.
3. Email-alert ingestion for blocked portals (Funda, Pararius+ instant alerts, Huurwoningen premium alerts, Kamernet): user-owned mailbox forwarding to a dedicated address, parse alert emails. Pararius+ instant alerts are a paid feature, so users would need that tier; free is daily only [T].
4. User-forwarded alerts / "paste a link" command: covers Facebook groups and any one-off link without us crawling anything.
5. Sitemaps/RSS/JSON endpoints and conditional requests where the site offers them (recon already found none returning validators).
6. Partnerships: ask individual Delft/Den Haag agencies (or a platform vendor) for a feed/token; agencies can issue Realworks/Kolibri/Yes-co tokens themselves. Realistic only for a few friendly agencies, and as a pitch ("free reach to tenants").
7. Application help without automation of third-party forms: ready-made message templates (Stekkies, Rentbird), a search-buddy mode (second person gets same alerts), application tracker (already have Applied/Not interested), direct mailto/contact-link buttons to the agent. Stekkies explicitly refers matches to the agent directly.
8. De-duplicate across sources (same listing on several sites) since competitors' site counts overstate unique supply; our dedupe key is per-source today, so cross-source address matching could cut duplicate alerts.
9. Transparent per-source toggles (RentSlam offers this) and a visible source list, which Findify and Stekkies do not show.

### 3.3 What they do that we deliberately won't, and why it matters
- Scraping Funda/Pararius/Kamernet despite bot protection: Pararius terms reportedly prohibit it and assert database rights; Funda deploys anti-bot vendors. Evading challenges risks account/IP bans and legal exposure, and fails when the vendor tightens. (Their methods are not public; this is inference from the claims of coverage.)
- Auto-applying through the user's logged-in portal session via hidden tabs/extension or form-filling bots (Uprent, RentHunter, Findify Pro): automated form submission on sites that "do not officially allow" it [T gist]; risk to the tenant's account, and to us as the facilitator. Our "Apply" button should only send mail/forms where the agency permits contact via email or a documented form.
- "Verified" or "scam-checked" claims with no stated method (Stekkies, RentHunter): we should not claim verification we do not do.
- Marketing speed figures ("within 30 seconds", "median 3 s") with no measurement: publish our own measured detection latency (we log `source_runs`) instead.
- Proprietary-data reuse beyond what a site allows (full display where agents restrict it; Huurzone shows only partial listings when agents restrict display): we should link back and show only a summary where a site's terms demand it.

## 4. Gaps worth closing next
- Read Pararius and Funda terms and robots.txt by hand in a browser (automated fetch was refused).
- Check each named Delft/Den Haag agency's site platform and robots.txt.
- Run our own alert-latency comparison using a user's real alert emails (only way to get real speed data).
- Look for Rentbird/Stekkies/RentSlam hiring pages directly on their sites and LinkedIn; the searches here found none.
