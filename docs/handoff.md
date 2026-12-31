# Handoff: Rental Discovery and Application Automation Platform

**Date:** 31 December 2026  
**Project status:** Architecture and requirements defined; existing codebase has not yet been inspected.  
**Primary objective:** Extend the user's existing Python rental scraper and Discord bot into a nationwide rental discovery and application platform without replacing working functionality.

---

## 1. Executive summary

The user has an existing rental scraper that sends results to a Discord bot. It is written in Python and hosted with Docker. The current configured sources are:

- NRW Woningen
- Vesteda
- Huurwoningen
- BPD Woningfonds (`bpdhuurfonds`)
- IkWilhuren

The intended next step is to inspect the existing repository and integrate new capabilities incrementally. Do not start over or prescribe a wholesale rewrite before reviewing the code.

The target system should:

1. Continue scraping the five existing sources.
2. Discover additional rental websites across the Netherlands automatically.
3. Prioritise direct landlords, property managers, developers and rental agents over aggregators.
4. Keep a human approval step before activating a newly discovered source.
5. Normalise and deduplicate rental listings across sources.
6. Provide a standalone web dashboard alongside the existing Discord interface.
7. Automate rental applications where the website and workflow permit it, with human intervention for identity verification, MFA, CAPTCHAs and unsupported steps.
8. Track source health, listing changes and application status.

The user wants a practical, maintainable implementation integrated into the existing project.

---

## 2. User decisions and requirements

### 2.1 Existing technology and deployment

| Area | Current / chosen direction |
|---|---|
| Scraper | Python |
| Hosting | Docker |
| Existing user interface | Discord bot |
| Additional interface | Standalone web dashboard |
| Integration strategy | Extend the existing project |
| Source discovery | Hybrid: automatic discovery, manual approval |
| Search infrastructure | Multiple search API providers |
| Application automation | Automate where permitted; human-in-the-loop when necessary |

Do not assume the repository already uses the proposed technologies below. Inspect its actual dependencies, structure and deployment first.

### 2.2 Geographic coverage

Search the whole Netherlands, with weighted priorities:

1. **Priority 1:** The Hague, Rotterdam and surrounding municipalities.
2. **Priority 2:** The rest of the Randstad.
3. **Priority 3:** All other Dutch regions.

Nationwide coverage must remain enabled. Lower-priority regions must not be excluded.

The geographic priority should be configurable rather than hardcoded into scraper logic.

### 2.3 Property types

Include all residential rental types, not only apartments and houses:

- Apartments
- Houses
- Studios
- Rooms
- Shared accommodation
- New-build rental properties
- Senior housing
- Other residential rental categories

Preserve the source's original property-type label as well as a normalised category.

### 2.4 Source preferences

Discover both aggregators and direct sources, but prioritise direct sources:

- Private and institutional landlords
- Property managers and vastgoedbeheerders
- Rental estate agents and verhuurmakelaars
- Housing developers and new-build rental projects
- Housing associations where relevant
- Rental listing portals and aggregators

The system should be able to find sources beyond a fixed, manually maintained list.

---

## 3. Target architecture

The following is the intended logical architecture, not a requirement to adopt every component immediately.

```text
                    ┌────────────────────────┐
                    │ Search API providers   │
                    │ Directories / links    │
                    │ Existing listing data  │
                    └───────────┬────────────┘
                                │
                    ┌───────────▼────────────┐
                    │ Discovery engine       │
                    │ Query generation       │
                    │ Domain discovery       │
                    │ Candidate deduplication│
                    └───────────┬────────────┘
                                │
                    ┌───────────▼────────────┐
                    │ Source intelligence    │
                    │ Classification         │
                    │ Feasibility / policy   │
                    │ Manual approval        │
                    └───────────┬────────────┘
                                │ Approved sources
                    ┌───────────▼────────────┐
                    │ Integration engine     │
                    │ API / XML / RSS        │
                    │ HTML / Scrapy          │
                    │ Playwright if needed   │
                    └───────────┬────────────┘
                                │
                    ┌───────────▼────────────┐
                    │ Rental intelligence DB │
                    │ Normalisation          │
                    │ Geocoding              │
                    │ Deduplication          │
                    │ Listing history        │
                    └───────────┬────────────┘
                                │
               ┌────────────────┴────────────────┐
               │                                 │
      ┌────────▼────────┐               ┌────────▼────────┐
      │ Discord bot     │               │ Web dashboard   │
      │ Alerts / review │               │ Search / review │
      └─────────────────┘               └─────────────────┘

                    ┌────────────────────────┐
                    │ Application engine     │
                    │ Applicant profile      │
                    │ Document management    │
                    │ Browser automation     │
                    │ Human approval / checks│
                    └────────────────────────┘

                    ┌────────────────────────┐
                    │ Monitoring and jobs    │
                    │ Schedulers / queues    │
                    │ Source health          │
                    │ Logs / alerts          │
                    └────────────────────────┘
```

### 3.1 Suggested technology choices

Use these as candidates and validate them against the existing codebase:

- **Python:** Existing scraper, adapters and backend.
- **PostgreSQL:** Primary database.
- **PostGIS:** Geographic queries and region matching.
- **Redis:** Queue and cache.
- **Celery:** Background jobs if the current scheduler is insufficient.
- **Scrapy:** Structured crawling where appropriate.
- **Playwright:** JavaScript-heavy sites and permitted browser-based application workflows.
- **FastAPI:** Backend API.
- **React + TypeScript:** Standalone dashboard.
- **Existing Discord library/bot:** Preserve and extend it.
- **Docker Compose:** Local and self-hosted orchestration.

Avoid adding services merely because they appear in this proposal. Introduce them when there is a concrete need.

### 3.2 Suggested Docker services

A possible eventual deployment:

- `api`
- `dashboard`
- `discord-bot`
- `discovery-worker`
- `crawl-worker`
- `browser-worker`
- `application-worker`
- `scheduler`
- `redis`
- `postgres`

These may be combined initially. The current Docker setup must be inspected before deciding how to split processes.

---

## 4. Discovery engine

### 4.1 Objective

Automatically identify new websites and organisations advertising residential rental properties in the Netherlands, then add promising candidates to a review queue.

Discovery must not automatically activate a scraper.

### 4.2 Discovery methods

Use multiple independent channels:

1. **Search APIs**
   - Evaluate providers such as Brave Search API, Tavily, Google Programmable Search Engine or other currently supported providers.
   - Start with two providers if cost and coverage justify it.
   - Check current availability, pricing, quotas and terms before implementation.
2. **Generated search queries**
   - Combine Dutch rental terms with municipalities, regions and source categories.
   - Examples: `huurwoningen`, `vrije sector huur`, `woning huren`, `verhuur`, `verhuurmakelaar`, `vastgoedbeheer`, `nieuwbouw huurwoningen`, `woningaanbod`.
3. **Existing source intelligence**
   - Extract named landlords, developers, agents and property managers from current listing pages where permitted.
   - Find their official rental portfolio websites.
4. **Directories and industry listings**
   - Identify property managers, housing providers and rental agents.
5. **Website structure**
   - Inspect publicly accessible sitemaps, RSS/XML feeds, structured data and public navigation.
6. **Known-domain expansion**
   - Follow relevant links from already approved sources, while recording why each candidate was discovered.

### 4.3 Candidate lifecycle

Use explicit source states:

```text
discovered
    ↓
analysing
    ↓
pending_review
    ↓
approved → testing → active
    │                    │
    ├── rejected         ├── paused
    ├── blocked          └── broken
    └── needs_more_info
```

The exact state names can be adapted to the existing codebase.

A source should not become active until a user has approved it and required checks have passed.

### 4.4 Source review information

For each candidate, show:

- Name and primary domain
- Official website URL
- Source category (direct landlord, agent, property manager, aggregator, etc.)
- Discovery method and discovery date
- Geographic coverage
- Property types
- Likely listing volume, if measurable
- Available integration method (API, feed, HTML, etc.)
- Authentication requirements, if any
- Terms and access restrictions reviewed
- Robots and rate-limit observations
- Test results and extraction quality
- Maintenance complexity
- Reason for recommendation

A numerical source score may help prioritise review, but it must never override a legal, contractual or technical prohibition.

---

## 5. Source integration engine

### 5.1 Integration types

Support a controlled set of integration types:

- `api`
- `xml`
- `rss`
- `html`
- `scrapy`
- `playwright`
- `manual`

Prefer the least complex and most stable method available. Use browser automation only where necessary.

### 5.2 Adapter contract

A common interface should make sources interchangeable. Example:

```python
from abc import ABC, abstractmethod

class RentalSourceAdapter(ABC):
    @abstractmethod
    async def health_check(self):
        ...

    @abstractmethod
    async def discover_listings(self):
        ...

    @abstractmethod
    async def extract_listing(self, listing_url):
        ...

    @abstractmethod
    async def normalise_listing(self, raw_data):
        ...

    async def close(self):
        pass
```

This is illustrative. Adapt it to the repository's existing sync/async conventions and error handling.

Keep scraping adapters separate from application adapters. A site may permit public listing retrieval but not automated application submission.

### 5.3 Adapter quality controls

Each adapter should have:

- Defined configuration and source identifier
- Request timeout and retry policy
- Rate limiting
- Error classification
- Health check
- Last successful crawl timestamp
- Extraction tests using representative fixtures
- Required-field validation
- Logging that excludes credentials and personal data

Do not deploy automatically generated scraper code. Any generated or modified adapter must be tested and approved before activation.

---

## 6. Rental data model

A relational database is recommended once the current data flow has been inspected.

### 6.1 Suggested entities

| Entity | Purpose |
|---|---|
| `sources` | Approved and candidate rental websites |
| `source_endpoints` | Feeds, APIs and crawl entry points |
| `source_discovery_events` | How and when a source was found |
| `source_crawl_runs` | Crawl history and metrics |
| `listings` | Canonical rental property record |
| `source_listings` | Site-specific advertisement |
| `listing_observations` | Historical changes over time |
| `property_types` | Original and normalised property types |
| `locations` | Address, postcode and geographic data |
| `applicant_profiles` | User-defined application profile |
| `documents` | Secure references to application documents |
| `applications` | Application records and statuses |
| `application_events` | Audit trail of application actions |

### 6.2 Important modelling principles

**Separate a property from its advertisements.** The same apartment may appear on several websites. `listings` represents the canonical property; `source_listings` represents each source-specific advert.

**Keep history.** Do not overwrite all previous data. Record observations so the system can identify:

- First-seen date
- Last-seen date
- Rent changes
- Availability changes
- Listing disappearance
- Source freshness

**Deduplicate carefully.** Candidate matching can use:

1. Exact source listing ID
2. Canonical URL
3. Normalised address and postcode
4. Coordinates
5. Rent and floor area
6. Image or description similarity, where permitted

Do not merge uncertain fuzzy matches automatically. Mark them as possible duplicates for review.

**Use PostGIS where practical.** Store coordinates and support distance/region matching. Keep geographic priorities configurable.

**Use JSONB selectively.** Source-specific fields can be stored in JSONB, but common search and filtering fields should be normalised.

---

## 7. Application automation

### 7.1 Objective

Automate repetitive application steps where the website's rules and technical workflow permit it. The system should not attempt to defeat security or identity checks.

### 7.2 Proposed workflow

1. User creates and maintains an applicant profile.
2. User stores or selects required documents.
3. A suitable listing is identified.
4. The system checks whether the listing/source supports an application workflow.
5. The user reviews the property and application details.
6. The application adapter opens the relevant site.
7. Where permitted, the system fills known fields and uploads selected documents.
8. The workflow pauses for required user actions such as MFA, CAPTCHA or identity verification.
9. Before final submission, obtain explicit user confirmation whenever submission creates a binding commitment, sends sensitive information, incurs a fee or otherwise has material consequences.
10. Record the result and verify the portal status where possible.

### 7.3 Browser sessions

Playwright may be used for permitted browser workflows.

- Use a separate, controlled session per website where practical.
- Allow the user to log in manually and complete MFA.
- Protect stored session state as credentials.
- Encrypt sensitive session data at rest.
- Do not log cookies, passwords, tokens or document contents.
- Expire or revoke sessions when no longer needed.

### 7.4 Application status model

Suggested statuses:

```text
new
ready_for_review
awaiting_user
in_progress
awaiting_identity_check
awaiting_submission_confirmation
submitted
submission_unknown
rejected
accepted
withdrawn
expired
failed
```

`submission_unknown` is important. If a browser or worker crashes during submission, do not blindly retry. First reconcile the application status on the portal to avoid duplicate submissions.

### 7.5 Human-in-the-loop boundaries

Do not bypass:

- DigiD
- iDIN
- Datakeeper
- CAPTCHA
- MFA or other access controls
- Anti-bot protections

Pause and request user intervention instead.

Do not automatically make payments, accept binding terms, sign agreements or submit a consequential application without the appropriate explicit user approval.

---

## 8. Dashboard and Discord

### 8.1 Web dashboard

The dashboard should eventually include:

**Overview**
- Active sources
- New listings today
- Pending source candidates
- Active applications
- Source and worker health

**Discovery**
- Candidate source queue
- Candidate details and evidence
- Approve, reject or request more information

**Sources**
- Active/paused/broken status
- Integration type
- Last successful crawl
- Listing count
- Error rate
- Test and health-check results

**Properties**
- Search and filters
- Geographic map
- Rent, property type, area and availability
- Duplicate review
- Listing history

**Applications**
- Application status
- Required next action
- Submitted date
- Portal/source
- Event history

**Monitoring**
- Worker status
- Queue depth
- API usage
- Browser sessions
- Recent errors and logs

Protect applicant data and documents with strict access controls.

### 8.2 Discord bot

Preserve the existing bot and add commands only where they fit its current command structure.

Potential commands:

```text
/discovery run
/discovery status
/sources pending
/sources approve
/sources reject
/sources pause
/sources test
/rentals latest
/rentals search
/applications status
/system health
```

A candidate-source notification should include the website, category, geography, discovery reason, proposed integration type, policy-review status and test result.

Approval should not be possible until mandatory checks are complete.

---

## 9. Security, privacy and compliance

This project handles personal data and may handle identity and financial documents. Security must be designed in from the beginning.

- Keep secrets out of source control.
- Use environment variables or a suitable secrets manager.
- Encrypt sensitive data at rest and in transit.
- Restrict access to applicant profiles and documents.
- Use private document storage.
- Apply data minimisation and retention limits.
- Provide a way to delete applicant data and documents.
- Keep an audit trail for application actions and source approvals.
- Do not include passwords, cookies, tokens or document contents in logs.
- Protect backups and test restoration.
- Respect website terms, robots directives, rate limits and access controls.
- Publicly accessible content is not automatically permission for bulk extraction.
- Record the access method and relevant restrictions for each source.

Legal and technical review is required before enabling a source or automated application workflow. A source score cannot replace that review.

---

## 10. Monitoring and operational reliability

Track at least:

- Last successful crawl per source
- Crawl duration
- Listings found and updated
- Extraction validation failures
- HTTP and browser errors
- API quota and spend
- Queue depth and job failures
- Worker health
- Application workflow outcomes

Provide alerts for:

- A source repeatedly failing
- A source returning zero listings unexpectedly
- A major change in extracted field completeness
- Search API quota or cost thresholds
- Stuck application workflows
- Database or queue availability issues

Workers should be restartable and jobs should be idempotent where possible.

---

## 11. Implementation roadmap

Build in stages and keep the existing scraper operational throughout.

### Phase 0 — Repository inspection

**First task once the repository is available.**

- Inspect the directory structure and current entry points.
- Identify scraper architecture and each of the five source integrations.
- Inspect Discord bot commands and notification flow.
- Inspect Dockerfile and Compose configuration.
- Identify persistence, scheduling, configuration and logging.
- Map the current listing data model.
- Identify tests and deployment assumptions.
- Document the existing behaviour before changing it.

**Deliverable:** Codebase assessment and an incremental migration plan tied to the actual repository.

### Phase 1 — Stabilise and standardise the existing project

- Preserve all five existing sources.
- Introduce or formalise a common listing schema.
- Standardise source configuration and adapter interfaces.
- Add source health and crawl-run tracking.
- Improve error handling and structured logging.
- Add regression tests for existing source behaviour.
- Add a source registry without breaking the existing Discord flow.

**Acceptance:** Existing sources still work and their output remains compatible with current user workflows.

### Phase 2 — Discovery foundation

- Integrate two suitable search API providers, subject to current pricing and terms.
- Build query generation for Dutch rental sources and regions.
- Discover domains and candidate websites.
- Record discovery events and candidate metadata.
- Deduplicate candidate domains.
- Send candidate notifications to Discord.

**Acceptance:** New candidate sources can be discovered and queued without being activated automatically.

### Phase 3 — Source intelligence and approval

- Classify source type and geographic coverage.
- Assess integration feasibility.
- Record access restrictions and policy-review outcome.
- Build candidate review in Discord and/or dashboard.
- Add test-before-activation workflow.

**Acceptance:** Only manually approved and successfully tested sources can become active.

### Phase 4 — Dynamic integrations

- Implement API/feed integrations first.
- Add reusable HTML/Scrapy configurations where suitable.
- Add custom adapters for unique sites.
- Add adapter fixtures and extraction validation.
- Add pause/broken-source handling.

**Acceptance:** A new source can be added through the source registry and adapter system without modifying unrelated scraper code.

### Phase 5 — Rental intelligence

- Introduce PostgreSQL if not already present.
- Add canonical listings and source-specific advertisements.
- Add deduplication and duplicate review.
- Add listing observations/history.
- Add geocoding and geographic priorities.
- Add dashboard search and map.

**Acceptance:** The same property advertised by multiple sources can be represented coherently, with source provenance and history retained.

### Phase 6 — Application automation

- Build applicant profile and secure document handling.
- Implement application status and event tracking.
- Build a generic browser workflow framework.
- Add site-specific application adapters only after workflow and policy review.
- Add user checkpoints for identity checks and consequential submission.
- Implement reconciliation for uncertain submissions.

**Acceptance:** A permitted test workflow can be completed without duplicate submissions, and unsupported or protected steps pause safely.

### Phase 7 — Production hardening

- Backups and restore tests
- Security review
- Retention and deletion controls
- Monitoring and alerting
- Worker recovery
- API spend limits
- Load and failure testing
- Deployment documentation

---

## 12. Initial engineering acceptance criteria

Use measurable criteria for the first production-ready release:

- All active sources have a recorded integration method and review status.
- Existing five sources continue to function after migration.
- Required listing fields are validated against a representative test dataset.
- Candidate discovery never activates a source automatically.
- Duplicate matches with low confidence are flagged rather than silently merged.
- Application submissions are idempotent and recover safely from uncertain outcomes.
- Credentials and applicant documents are not exposed in logs.
- Workers can restart without corrupting source or application state.

A proposed target of at least 95% extraction accuracy for mandatory fields can be used on a defined validation dataset, but it is a test target, not a guaranteed result for every website.

---

## 13. Immediate next steps

The user should provide the existing project as a ZIP or repository snapshot, with secrets removed.

Useful files to include:

- Python scraper modules
- Discord bot modules
- `Dockerfile`
- `docker-compose.yml` or Compose files
- `requirements.txt`, `pyproject.toml` or other dependency files
- Configuration examples
- Existing database schema or models
- Tests
- README and deployment notes

Remove or replace:

- Discord bot tokens
- API keys
- Passwords
- Cookies and browser session files
- Applicant personal information
- Identity or financial documents
- Production database dumps containing personal data

An `.env.example` with variable names and dummy values is useful.

### First work to perform after receiving the repository

1. Map the existing architecture and runtime flow.
2. Identify the smallest safe integration points.
3. Document what should remain unchanged.
4. Propose the first code changes and database migrations.
5. Implement Phase 1 before building the wider platform.

Do not assume that the repository matches the proposed architecture. The actual codebase is the source of truth.

---

## 14. Open technical decisions

These decisions should be made after repository inspection and targeted testing, not guessed in advance:

- Current database and whether migration to PostgreSQL is necessary.
- Existing scheduler and whether Celery/Redis is warranted.
- Which two search API providers offer the best current coverage, terms and cost.
- Geocoding provider and cost controls.
- Dashboard authentication and deployment model.
- Document storage provider and encryption strategy.
- Which sources permit which forms of automated retrieval and application.
- Whether application automation should be a separate service or a worker in the existing deployment.
- Hosting capacity and browser-worker resource requirements.

---

## 15. Working principles

1. **Extend, don't replace.** Keep the current scraper and Discord bot working.
2. **Discover broadly, activate cautiously.** Candidate discovery is automatic; source activation requires human approval.
3. **Prefer direct sources.** Aggregators remain useful, but direct landlord and property-manager sources have priority.
4. **Keep the Netherlands-wide scope.** Geographic priorities influence ranking, not eligibility.
5. **Use adapters.** Avoid hardcoding every source into a monolithic scraper.
6. **Preserve provenance and history.** Every listing should retain where it came from and how it changed.
7. **Separate scraping from applications.** They have different permissions, risks and failure modes.
8. **Keep the user in control.** Identity checks, protected workflows and consequential submissions require human involvement.
9. **Make operations observable.** Source health, crawl outcomes and application states must be visible.
10. **Inspect before implementing.** Do not write a code-specific migration plan until the actual repository has been reviewed.

---

**Current handoff state:** Requirements and target architecture are documented. The existing repository has not yet been supplied or inspected. The next concrete action is repository intake and Phase 0 assessment.
