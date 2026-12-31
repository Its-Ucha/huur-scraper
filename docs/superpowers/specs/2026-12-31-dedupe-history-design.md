# Cross-source duplicates and listing history — short design

**Why:** with Vastgoed Nederland live, one home can be listed by several sources (Vastgoed Nederland carries Verra, Rotsvast and other agencies' stock). A profile should get one alert per home, not one per source. The roadmap pairs this with history: remembering how a home changed.

**User decision (2026-12-31):** "dive in" — all calls below are the controller's.

**Approaches considered:**
1. Merge duplicates at dispatch time per profile (chosen): storage stays one row per source advert; dispatch skips a match when the profile already got, or marked, the same home from another source. Small, reversible, no migration of existing data.
2. Canonical `properties` table with adverts linked to it (handoff.md's long-term model): a bigger schema change that every reader would have to follow; worth it with the dashboard, not now.
3. Dedupe at scrape time (drop the second source's row): loses data and the second source's Apply route.

**Same-home rule (conservative; a false merge costs a missed alert, a missed merge costs a duplicate alert):**
- different sources; both places resolve to the same municipality;
- same street after normalising the title (lowercase, no postcode, no city, no punctuation; the house number is the first number after the street);
- house numbers equal when both titles have one;
- rent present on both and within 5 %; area present on both and within max(3 m², 5 %).

**Dispatch:** for each profile, a match is skipped (and its key recorded, so it never comes back) when a same-home listing from another source was already alerted to the profile or is marked by it (Applied or Not interested). Two same-home matches new in one dispatch: the first in candidate order is sent, the other recorded.

**History:** a `listing_events` table (listing ref, time, kind, old value, new value) written by `upsert_listing`: `rent` and `area` when a source's listing reappears with a new value (a new dedupe key for the same ref), `available` / `unavailable` when availability flips. A rent-change alert shows the previous rent ("€2,150 (was €2,300)").

**Not now:** a canonical property table, disappearance detection (paged sources read partially), a history command or dashboard view.
