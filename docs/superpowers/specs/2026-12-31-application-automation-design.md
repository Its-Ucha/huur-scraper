# Applying from Discord: design

Date: 2026-12-31
Status: approved by user 2026-12-31
Builds on: `docs/handoff.md` (Phase 6), `docs/superpowers/specs/2026-12-31-phase0-assessment.md`

## Why

The rental market around Den Haag is extremely competitive. The user's odds improve in two ways: seeing more listings, and getting an application in quickly for every listing that matches. This project covers the second. Today the bot posts an alert, and the user goes to the site and applies by hand.

Research on the current sources (public pages, 2026-12-31) showed that speed matters differently per site:
- **First-come sites:** The Hague Real Estate invites the first ten people who register by email to a viewing, so minutes count.
- **Lottery or ranking sites:** BPD, IkWilhuren and Vesteda pick by lottery or ranking. Speed matters less there, but missing a listing means missing the draw. Applying to *everything that matches* is what counts.

A paid multi-user product is a possible later step. It is not part of this project, but nothing here should block adding accounts, login or payments later.

## Goals

1. An **Apply** button on alerts. Tapping it sends the application for the user without leaving Discord.
2. **Every site the user gets alerts from can eventually be applied to.** This happens one site at a time, through a hand-written apply adapter per site or per shared platform.
3. Applications are tracked per user: queued, sent, needs you, failed, and unclear.
4. **No duplicate applications**, including after a crash or restart.
5. The existing bot keeps working unchanged for anyone who doesn't use applying.

## Non-goals (this project)

- **Fully automatic applying without a tap.** The user chose "a button for now". The design shouldn't make adding it later hard.
- **An AI browser agent for unknown sites.** Recorded under "Upgrade path" below.
- **Storing documents** (ID, payslips, employer statements). On the portals in scope, documents live in the user's own portal account or are requested after a viewing. Email first contact doesn't need them. This gets revisited if a specific adapter needs an upload.
- **Identity checks:** iDIN, Datakeeper and DigiD flows stay with the user.
- The web dashboard, source discovery, cross-source dedupe and nationwide municipality data. Those are separate projects in the agreed order.

## Anti-goals (failure even if it "works")

- An application sent twice to the same listing.
- Anything that solves, bypasses or works around a CAPTCHA, MFA, an identity check or an anti-bot measure. The adapter stops and hands the step to the user.
- Personal data or credentials appearing in logs, ops messages, or any channel other than the owner's private one.
- An existing alert, button (`ls:<action>:<source>:<id>`), mark or profile breaking.
- A submit request being retried automatically.

## Decisions

| Topic | Decision | By |
|---|---|---|
| Order vs. the rest of the handoff | Quick fixes, then **applying (this)**, then more sources, then history/dedupe, then dashboard with login | user (3 before 2) |
| Approach | **A: hand-written apply adapter per site or platform.** C noted as the upgrade. | user |
| Trigger | A button on the alert, one tap | user |
| Coverage goal | Any site eventually; adapters are added over time | user |
| IkWilhuren | Stays a SCRAPE source, despite its FAQ saying scrape software isn't allowed. The user was told and decided. | user |
| Paid platform | Later. Keep every new table keyed to a user, and keep secrets encrypted. | user |
| Who can apply | **Only the operator at first.** Built per user, but gated by an allowlist (`APPLY_USER_IDS`). Others get access later by adding their id; they see no Apply button, `/applicant` or `/accounts` until then. | user |
| Mail provider | **Gmail**, SMTP with an app password (`smtp.gmail.com:587`, STARTTLS; needs 2-step verification). No OAuth in v1. | user |
| Email-based sites | One shared `email` adapter, configured per source (address, subject) | Claude, correctable |
| Sites without an adapter | No Apply button; the existing Applied / Not interested stay | Claude, correctable |
| Where it runs | Inside the existing bot process, in a background worker; no new container in v1 | Claude, correctable |
| HTTP vs. browser | Plain `httpx` per adapter by default. Playwright only if a portal can't be driven without JavaScript, and that returns to the user first (image size, homelab memory). | Claude, correctable |
| Secrets | Applicant data, portal logins and SMTP credentials are encrypted at rest with a key from `.env` | Claude |

## Approaches considered

**A. Hand-written apply adapter per site (chosen).** Fast, essentially free to run, and predictable. New sites wait for an adapter, so "any site" arrives gradually. Shared platforms help: one adapter for the MVGM platform covers IkWilhuren and possibly BPD, and one `email` adapter covers every email-apply agent.

**B. An AI agent applies everywhere.** Claude drives a headless browser on the homelab, works on unseen sites, and pauses for logins and checks. Rough cost at about 300 applications a month: ~$150–300 on Opus 5.5 and ~$75–150 on Sonnet 5.5. It's slower (minutes per application) and less predictable. Rejected for now on cost and predictability.

**C. A route per site: email, scripted portal adapters, then an AI agent for the rest (noted as the upgrade).** The agent's successful runs on a site become draft scripts for approval. Cost falls over time; ~$20–75 a month is estimated if about 1 in 4 applications goes to the agent. A is the first two layers of C, so building A well is the first half of C.

(Cost figures are estimates from published API prices, not measurements.)

## How it works

```
alert posted ── [Apply] [Applied] [Not interested]
                   │
   tap ──► handler (defer) ──► applications row: queued ──► apply worker queue
                                                              │
                         ApplyWorker (asyncio task, 1 job at a time)
                           └─ asyncio.to_thread(adapter.apply(ctx))
                                 ├─ login / prepare  (failures → failed or awaiting_user)
                                 ├─ ctx.checkpoint_submitting()   ← persisted before the irreversible request
                                 ├─ submit (no retry)
                                 └─ result → submitted | submission_unknown | failed
                           └─ post result under the alert; on submitted → set Applied mark + pin
```

### The Apply button

- A new action on the existing dynamic button: `ls:apply:<source>:<id>`. The `ListingActionButton` regex in `src/bot/listing_actions.py` gains `apply`. Old messages keep working because their ids don't change.
- `build_listing_view` shows **Apply** next to Applied / Not interested when all of these hold:
  - the source has an enabled apply adapter,
  - applying is on (`APPLY_ENABLED` and a valid `APPLY_SECRET_KEY`),
  - the profile owner is in `APPLY_USER_IDS`.

  Otherwise the alert looks exactly as it does today.
- Whether the user is *ready* is checked on tap, not when the alert is posted: applicant fields the adapter needs, and for portal adapters a linked account. If they're missing, the tap replies ephemerally with what to set up (`/applicant`, `/accounts`) and queues nothing. That way, alerts posted before the user finished setup still work once they have. Alerts posted before applying was switched on keep their old buttons. Old messages are never edited, and the weekly clear removes them anyway. (Claude's call, after review: the notifier doesn't keep message ids, and editing old alerts would touch dispatch and the notifier, which are on the must-not-change list.)
- Only the channel owner can press it (`owns_alert_channel`, as now).
- Tapping defers, then creates the application row. If a row already exists for this profile and listing and it is in any state other than `failed`/`cancelled`, nothing is queued. The user gets an ephemeral reply with the current state.
- The handler replies ephemerally "Applying…". The outcome is posted as a reply to the alert in the user's private channel.
- On `submitted`, the existing Applied mark is set. The worker then edits that alert message (the one the button was pressed on; its id is stored in `applications.alert_message_id`) with the applied restyle and pins it, reusing `build_listing_embed` and the pin logic from `listing_actions.py`. The footer says it was applied by the bot.

### States

`queued → submitting → submitted`, plus `awaiting_user`, `failed`, `submission_unknown` and `cancelled`.

| State | Meaning | What the user sees / can do |
|---|---|---|
| `queued` | Waiting for the worker | "Applying…" |
| `submitting` | The irreversible request is in flight | nothing new |
| `submitted` | The site confirmed (status code plus a confirmation marker the adapter checks) | Reply "Applied ✓", alert marked Applied |
| `awaiting_user` | The adapter hit a step it must not do: login needs MFA/CAPTCHA, account missing, the site asks for something unknown. **Nothing was sent.** | Reply with what's needed, the listing link, and a **Retry** button |
| `failed` | An error before the submit step. **Nothing was sent.** | Reply with a short reason and a **Retry** button |
| `submission_unknown` | A crash, timeout or unexpected response *during* submit | Reply: "May or may not have been sent; check the site". Buttons **It was sent** / **It wasn't, retry**. **Never retried automatically.** |
| `cancelled` | The user dismissed a failed or awaiting one | — |

- On bot start, every row still in `submitting` becomes `submission_unknown`, and the user is told. A row in `queued` is re-queued, since nothing was sent yet.
- Retry is only offered from `failed`, `awaiting_user` and `submission_unknown` (after the user says it wasn't sent).

Every state change writes an `application_events` row.

### Adapters

Package `src/apply/`, mirroring `src/scrapers/`:

- `base.py`:
  - `ApplyAdapter` ABC with `name`, `needs_account: bool`, `required_fields() -> set[str]` and `apply(ctx: ApplyContext) -> ApplyResult`.
  - `ApplyContext` carries:
    - the `Listing`,
    - the decrypted `Applicant`,
    - the decrypted site account (if any) and the source's `apply:` config,
    - `Settings`,
    - `checkpoint_submitting()`: persists the state, and must be called immediately before the irreversible request,
    - `dry_run: bool`: run everything up to the submit request, then stop and return what *would* be sent, with personal data masked.
  - `ApplyResult(state, detail)`.
  - Synchronous and `httpx`-based, like the scrapers, using the same polite request helper for everything *except* the submit request. That request is sent exactly once, never with backoff or retry.
- `factories.py`: `APPLY_FACTORIES: dict[str, type[ApplyAdapter]]`.
- `sites/email.py`, `sites/vesteda.py`, `sites/mvgm.py`, `sites/nrw_wonen.py` (see "First adapters").
- `worker.py`: `ApplyWorker`. An `asyncio.Queue`, one job at a time, `asyncio.to_thread` for the adapter call. It is started in `HuurBot.on_ready` like the other loops. It does **not** take the scrape cycle lock; it only needs the DB.

Configuration lives in `src/config/sources.yaml` as an optional `apply:` block per source:

```yaml
  - name: thehaguerealestate
    mode: SCRAPE
    ...
    apply:
      adapter: email
      enabled: true
      to: info@thres.nl
      subject: "Inschrijving bezichtiging {address}"
```

`enabled: false` is the per-site kill switch. If an adapter fails with `failed` (not `awaiting_user`) three times in a row across all users, it is switched off automatically:
- the switch-off is stored in `bot_state` as `apply_disabled:<source>`,
- `[APPLY_DISABLED]` goes to ops,
- a control command turns it back on.

Each failure also posts `[APPLY_FAILED]` to ops, with source and application id only and no personal data.

### First adapters (order is Claude's proposal)

1. **`email`:** sends a templated Dutch application from the user's own Gmail over SMTP (stdlib `smtplib`, STARTTLS on `smtp.gmail.com:587`, with a Gmail app password). Host and port stay configurable in the linked SMTP account, so another provider that supports password login works without code changes.
   - The body is built from the applicant's motivation template plus listing details (address, price, link).
   - First user: `thehaguerealestate`. Before building, recon confirms how The Hague Real Estate takes registrations. Their public selection page says by email to `info@thres.nl`; recon checks whether it's one fixed address, a different one per listing, or a web form after all. If it's a form, THRE gets its own adapter, and `email` waits for the next email-apply site. Verra and Wobeco join if recon shows email is their route.
   - `submitted` means the SMTP server accepted the message. A copy goes to the user's own address.
2. **`vesteda`:** the user's Vesteda account, then a request for the listing, as described on their public "inschrijven" page. The iDIN check is a one-time step at account setup and stays with the user.
3. **`mvgm`:** IkWilhuren's viewing request with the user's account. The builder checks whether BPD's apply flow is the same platform (the scrapers already share `sites/mvgm.py`). If not, BPD gets its own adapter, or stays manual if Datakeeper is required up front.
4. **`nrw_wonen`:** the tenant portal (`dashboard.nrw-wonen.nl`).

Every portal adapter starts with recon done together with the user, using their real account. They record the login and apply requests from the browser's developer tools on a listing they actually want. That recording becomes the test fixture. If a portal turns out to need a real browser (JavaScript-only, request signing), work on that adapter stops and the Playwright question goes back to the user.

### Applicant data

One `Applicant` per profile, edited with `/applicant`: an ephemeral panel like `/profile`, with modals of up to five fields each.

- **Personal:** full name, email, phone, date of birth, current city.
- **Situation:** household size, employment type, employer, gross monthly income (household).
- **Motivation:** a free-text template with `{address}`, `{price}` and `{link}` placeholders, plus a signature.
- Adapters declare which of these they need. The panel shows which sites are "ready to apply".
- **Delete my applicant data** removes the applicant row and every linked account for that profile. It doesn't touch their search profile or alerts.

### Site accounts and SMTP

`/accounts` lists the sites with portal adapters, plus "Email (Gmail)". Each entry has **Link** and **Remove**. Link opens a modal: username and password for a portal, or for email the Gmail address and app password, with host and port prefilled for Gmail. Linking the email account sends a test login (no message is sent) and reports whether it worked.

- Passwords travel through a Discord modal to the bot. Accepted for v1. The future dashboard with login is the better place, and the doc for that project should move this there.
- Session cookies from a successful login are stored encrypted, to avoid logging in on every application. A stored session that has expired is replaced by a fresh login.

### Storage (new tables in `SQLiteStore._init_db`)

| Table | Columns | Notes |
|---|---|---|
| `applicants` | `profile_id PK → profiles.id`, `data_encrypted BLOB`, `updated_at` | The whole applicant as one encrypted JSON blob |
| `site_accounts` | `(profile_id, site) PK`, `username_encrypted`, `secret_encrypted`, `session_encrypted` NULL, `updated_at`, `last_login_ok_at` NULL | `site` = adapter name or `smtp` |
| `applications` | `id PK`, `profile_id`, `listing_ref`, `dedupe_key`, `adapter`, `state`, `detail` (short, no PII), `alert_message_id` NULL, `created_at`, `updated_at`, `submitted_at` NULL | `UNIQUE(profile_id, listing_ref)`; Retry reuses the row |
| `application_events` | `id PK`, `application_id`, `at`, `from_state`, `to_state`, `note` | Audit trail |

- Deleting a profile deletes its applicant data and site accounts. Applications and events are kept, with no personal data in them.
- **SQLite gets `PRAGMA busy_timeout`** (e.g. 5 s) on every connection in `_connect`. The apply worker writes while a scrape cycle may be writing. Without the timeout, the second writer fails immediately with "database is locked".

### Encryption

- `cryptography`'s Fernet (new dependency) with `APPLY_SECRET_KEY` from `.env`, generated once.
- If the key is missing or invalid: applying is off, Apply buttons don't appear, `/applicant` and `/accounts` explain why, and everything else runs normally.
- Losing the key makes stored applicant data unreadable. The user re-enters it. `docs/deploy_portainer.md` says to keep the key with the other stack secrets.

### Logging and privacy

- Adapters never log request or response bodies, form fields, cookies or credentials. Log lines carry the application id, source, adapter and state.
- Ops messages carry the source, application id and a short reason only.
- Results are posted only in the owner's private channel or as ephemeral replies.

### Commands summary

| Command | Who | What |
|---|---|---|
| `/applicant` | profile owner | edit, view (masked) or delete applicant data; shows ready sites |
| `/accounts` | profile owner | link or remove site logins and SMTP |
| `/applications` | profile owner | recent applications with state, ephemeral |
| `/apply-adapters` | control | list adapters with on/off and recent failures; re-enable one that was auto-disabled |

`/status` gains one line: applying on/off and the queue length.

### Settings (`.env`, `Settings`, `.env.example`)

- `APPLY_ENABLED` (default `false`)
- `APPLY_SECRET_KEY` (Fernet key; required when enabled)
- `APPLY_USER_IDS` (comma-separated Discord user ids allowed to apply; empty means nobody)
- `APPLY_DRY_RUN` (default `false`): forces every adapter into `dry_run`, for first deploys

## Testing

- **Unit tests (unittest style):**
  - state machine transitions and the startup reconciliation,
  - double-tap and duplicate protection,
  - encryption round-trip and the missing-key behaviour,
  - button visibility rules,
  - email rendering,
  - each portal adapter against recorded fixtures, built the way `tests/test_vbent.py` patches `fetch_json`.
- **A test that the submit request is never retried:** the adapter's submit raises a timeout, the result is `submission_unknown`, and exactly one request was made.
- **The first live use of each adapter:** first with `APPLY_DRY_RUN=true` on a real listing, then one real application the user actually wants, watched.

## Rollout

1. Quick fixes (separate plan): Wobeco limit and filters, `auto_disable_on_block`, `source_runs` growth.
2. This project, behind `APPLY_ENABLED=false`. Applicant data, accounts, applications tables, worker and the `email` adapter ship first.
3. Turn it on for The Hague Real Estate (email).
4. Portal adapters one at a time, each with recon, then dry run, then a watched first use.

**Plan scope (Claude's call, after review):** the first implementation plan covers steps 2–3: the foundation, the `email` adapter, and The Hague Real Estate going live. Each portal adapter gets its own small plan after its recon session, because none of them can be written before recon.

## Left to the builder

- Each portal's exact request sequence, CSRF handling and confirmation marker. These come from recon with the user's account.
- Whether BPD shares the MVGM apply flow.
- Modal field grouping, wording, and the Dutch email template text, with an English variant if cheap.
- The worker's internal structure, and how results are attached to the alert (reply or thread).
- Whether `/apply-adapters` is its own command or a subcommand group.

## Upgrade path (approach C, later)

- An `agent` adapter implementing the same `ApplyAdapter` interface: Claude driving Playwright in a separate browser container, for sources with no hand-written adapter. It has a per-application and monthly spending cap.
- Successful agent runs saved as draft step scripts, which the user approves to become regular adapters.
- A live browser handover: when MFA or a CAPTCHA appears, the user gets a link to finish that step in the bot's browser session, and the session is saved encrypted.
- Document storage, once an adapter needs uploads. Prefer not storing documents at all: point to Datakeeper or Huurwoningcheck, or rely on each portal's own account. If storing is unavoidable, it needs a privacy (AVG/GDPR) review first, especially before holding anyone else's documents or charging users. The minimum would be BSN-masked copies only (e.g. made with KopieID), encrypted, deleted automatically after a set retention period, and deletable on request. A BSN may only be processed where a law allows it (UAVG art. 46).
- Optional auto-apply rules per profile (no tap) for sites where the first step commits to nothing.

None of these need changes to the tables or states above.
