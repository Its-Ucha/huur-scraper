# Applying from Discord Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add an **Apply** button to listing alerts. It sends an application through a per-site adapter, starting with a shared `email` adapter (Gmail SMTP), and goes live for The Hague Real Estate.

**Architecture:**
- A new `src/apply/` package holds models, encryption, storage access, adapters, a synchronous `run_application` runner, an `ApplyService` (who and what may apply) and an asyncio `ApplyWorker` queue.
- Discord glue lives in new `src/bot/apply_*.py` / `applicant_views.py` / `account_views.py` modules. They are wired into `HuurBot` without touching scraping or dispatch.
- Applications run one at a time in a worker thread. The runner, not the adapter, decides the final state: anything that goes wrong after `checkpoint_submitting()` becomes `submission_unknown`.

**Tech Stack:** Python 3.12, discord.py 2.7.1, SQLite (WAL), `cryptography` (Fernet), stdlib `smtplib`/`email`, unittest run by pytest.

**Spec:** `docs/superpowers/specs/2026-12-31-application-automation-design.md`. Read it before any task. This plan covers rollout steps 2–3 (foundation, `email` adapter, The Hague Real Estate live). Portal adapters get their own plans after recon.

## Global Constraints

- Run every command from the repo root: `.\.venv\Scripts\python.exe -m pytest tests -q` must stay green after every task (226 tests at start).
- The only new runtime dependency is `cryptography==44.0.2`, in `requirements.txt`.
- Applying is off unless `APPLY_ENABLED=true` **and** `APPLY_SECRET_KEY` is a valid Fernet key. Otherwise the bot runs exactly as today: no Apply button, and `/applicant` and `/accounts` explain why.
- Only Discord user ids in `APPLY_USER_IDS` may apply. Empty means nobody.
- Existing button ids `ls:applied|not_interested|undo:<source>:<id>`, the alert embed fields and colours, `dedupe_key`, alert-once dispatch and the weekly clear must not change.
- **The submit request is sent exactly once:** no `request_with_backoff`, no retry loop, no SMTP resend.
- Never log or post personal data, credentials, cookies, or request/response bodies. Log lines carry `application_id`, `source`, `adapter` and `state` only. Ops messages carry source, application id and a short reason.
- Blocking work (DB, SMTP) runs via `asyncio.to_thread`. `DiscordNotifier` methods are never called on the event loop thread (use `await asyncio.to_thread(bot.notifier.notify_ops, text)`).
- Schema changes go in `SQLiteStore._init_db` (`CREATE TABLE IF NOT EXISTS`), following the existing pattern.
- Commit messages match the repo style: an imperative sentence-case subject, a short body, and the trailer `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.

## Review Focus

1. **Access revoked after the button was posted:** the owner is removed from `APPLY_USER_IDS`, or the adapter is auto-disabled or set to `enabled: false`, after an Apply button is already in the channel. The tap must refuse with a clear ephemeral message and queue nothing. Test in Task 7.
2. **Listing no longer stored, or the alert is old:** the tap replies "This listing is no longer stored." The runner marks a queued job `failed` with "Listing no longer stored" and sends nothing. Tests in Tasks 4 and 7.
3. **`APPLY_SECRET_KEY` changed after data was saved:** decryption fails. `get_applicant`/`get_account` return `None` with a warning log (no personal data), the user is told to re-enter, and the worker never crashes. Test in Task 3.
4. **Gmail app password pasted as Google shows it** (`abcd efgh ijkl mnop`): spaces are stripped before storing. Test in Task 8.
5. **Non-ASCII text** (`Zoë Brühl`, `€`, a listing title with `ë`) and **missing address parts:** the email encodes as UTF-8, and `{address}` falls back to the listing title. Test in Task 5.

---

### Task 1: Settings, encryption and dependency

**Files:**
- Modify: `src/config.py`, `tests/helpers.py` (`make_settings` defaults), `requirements.txt`, `.env.example`, `docker-compose.yml`
- Create: `src/apply/__init__.py` (empty), `src/apply/crypto.py`
- Test: `tests/test_config.py`, `tests/test_apply_crypto.py`

**Interfaces:**
- Produces: `Settings.apply_enabled: bool`, `Settings.apply_secret_key: str`, `Settings.apply_user_ids: list[int]`, `Settings.apply_dry_run: bool`.
- Produces: `src/apply/crypto.py`:
  - `class InvalidKeyError(Exception)`
  - `class DecryptError(Exception)`
  - `class SecretBox` with:
    - `SecretBox.from_key(key: str) -> SecretBox` (raises `InvalidKeyError`)
    - `encrypt_json(value: dict) -> bytes`
    - `decrypt_json(token: bytes) -> dict` (raises `DecryptError`)
    - `generate_key() -> str` (staticmethod)

- [ ] **Step 1: Write failing tests**

```python
# tests/test_config.py — new class
class ApplySettingsTests(unittest.TestCase):
    def test_apply_defaults_off(self) -> None:
        s = _load({})
        self.assertFalse(s.apply_enabled)
        self.assertEqual(s.apply_secret_key, "")
        self.assertEqual(s.apply_user_ids, [])
        self.assertFalse(s.apply_dry_run)

    def test_apply_values_parsed(self) -> None:
        s = _load({"APPLY_ENABLED": "true", "APPLY_SECRET_KEY": " k ", "APPLY_USER_IDS": "1, 2", "APPLY_DRY_RUN": "yes"})
        self.assertTrue(s.apply_enabled)
        self.assertEqual(s.apply_secret_key, "k")
        self.assertEqual(s.apply_user_ids, [1, 2])
        self.assertTrue(s.apply_dry_run)

# tests/test_apply_crypto.py
class SecretBoxTests(unittest.TestCase):
    def test_round_trip_unicode(self) -> None:
        box = SecretBox.from_key(SecretBox.generate_key())
        token = box.encrypt_json({"full_name": "Zoë Brühl"})
        self.assertNotIn(b"Brühl", token)
        self.assertEqual(box.decrypt_json(token), {"full_name": "Zoë Brühl"})

    def test_bad_key_rejected(self) -> None:
        for key in ("", "not-a-key"):
            with self.assertRaises(InvalidKeyError):
                SecretBox.from_key(key)

    def test_other_key_cannot_decrypt(self) -> None:
        token = SecretBox.from_key(SecretBox.generate_key()).encrypt_json({"a": "b"})
        with self.assertRaises(DecryptError):
            SecretBox.from_key(SecretBox.generate_key()).decrypt_json(token)
```

- [ ] **Step 2: Run them to make sure they fail.** Run `.\.venv\Scripts\python.exe -m pytest tests/test_config.py tests/test_apply_crypto.py -q`. Expected: FAIL (`AttributeError`/`ModuleNotFoundError`).

- [ ] **Step 3: Implement.**
  - Add the four fields to `Settings` and to `load_settings`, using `_parse_bool`/`_parse_id_list`.
  - Add `apply_enabled=False, apply_secret_key="", apply_user_ids=[], apply_dry_run=False` to `make_settings`.
  - `SecretBox` wraps `cryptography.fernet.Fernet`, with JSON encoded as UTF-8 (`ensure_ascii=False`). `InvalidToken` becomes `DecryptError`.
  - Add `cryptography==44.0.2` to `requirements.txt` and `pip install` it into `.venv`.
  - Add `APPLY_ENABLED`, `APPLY_SECRET_KEY`, `APPLY_USER_IDS` and `APPLY_DRY_RUN` to `.env.example` (with a comment: generate the key with `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`, and keep it with the stack secrets, because losing it makes stored applicant data unreadable). Add them to `docker-compose.yml` `environment:` as `${APPLY_ENABLED:-false}`, `${APPLY_SECRET_KEY:-}`, `${APPLY_USER_IDS:-}` and `${APPLY_DRY_RUN:-false}`.

- [ ] **Step 4: Run the full suite.** Run `.\.venv\Scripts\python.exe -m pytest tests -q`. Expected: all pass.

- [ ] **Step 5: Commit** with the message "Add apply settings and encrypted secret box".

---

### Task 2: Apply models and per-source apply config

**Files:**
- Create: `src/apply/models.py`, `src/apply/config.py`
- Test: `tests/test_apply_models.py`

**Interfaces:**
- Produces: `src/apply/models.py`:
  - State constants `QUEUED="queued"`, `SUBMITTING="submitting"`, `SUBMITTED="submitted"`, `AWAITING_USER="awaiting_user"`, `FAILED="failed"`, `SUBMISSION_UNKNOWN="submission_unknown"`, `CANCELLED="cancelled"`.
  - `ALLOWED_TRANSITIONS: dict[str, frozenset[str]]`:
    - QUEUED → {SUBMITTING, FAILED, AWAITING_USER, CANCELLED}
    - SUBMITTING → {SUBMITTED, SUBMISSION_UNKNOWN}
    - FAILED → {QUEUED, CANCELLED}
    - AWAITING_USER → {QUEUED, CANCELLED}
    - SUBMISSION_UNKNOWN → {SUBMITTED, QUEUED, CANCELLED}
    - SUBMITTED → {}
    - CANCELLED → {QUEUED}
  - `REOPENABLE = frozenset({FAILED, CANCELLED})`: a new Apply tap re-queues these. Any other existing state blocks a new tap.
  - `APPLICANT_FIELDS: tuple[str, ...]` = `("full_name", "email", "phone", "date_of_birth", "current_city", "household_size", "employment_type", "employer", "gross_monthly_income", "motivation", "signature")`.
  - `@dataclass(frozen=True) class Applicant`: all of those fields, `str | None = None` except `household_size: int | None` and `gross_monthly_income: int | None`. Methods:
    - `to_dict() -> dict`
    - `from_dict(data: dict) -> Applicant` (classmethod; ignores unknown keys)
    - `missing(required: Iterable[str]) -> list[str]` (empty strings count as missing; result in `APPLICANT_FIELDS` order)
  - `@dataclass(frozen=True) class SiteAccount`: `site: str`, `username: str`, `password: str`, `host: str | None = None`, `port: int | None = None`, `session: dict | None = None`.
  - `SMTP_SITE = "smtp"`, `GMAIL_HOST = "smtp.gmail.com"`, `GMAIL_PORT = 587`.
  - `@dataclass(frozen=True) class Application`: `id: int`, `profile_id: int`, `listing_ref: str`, `dedupe_key: str`, `adapter: str`, `state: str`, `detail: str`, `alert_message_id: int | None`, `created_at: str`, `updated_at: str`, `submitted_at: str | None`.
  - `@dataclass(frozen=True) class ApplyResult`: `state: str`, `detail: str`, `preview: str | None = None`, `auto_disabled: bool = False`. `auto_disabled` is true when this outcome just switched the source's adapter off.
- Produces: `src/apply/config.py`:
  - `@dataclass(frozen=True) class ApplyConfig`: `source: str`, `adapter: str`, `enabled: bool`, `options: dict[str, str]`.
  - `load_apply_configs(path: Path) -> dict[str, ApplyConfig]` reads the optional `apply:` block of each source in `sources.yaml`. The block holds `adapter`, `enabled` (default `true`) and every other key as a string option. Sources without the block are absent from the result. `load_source_policies` stays unchanged and keeps ignoring the block.

- [ ] **Step 1: Write failing tests**

```python
class ApplicantTests(unittest.TestCase):
    def test_missing_lists_empty_and_none_in_field_order(self) -> None:
        a = Applicant(full_name="Zoë", email="", phone=None, motivation="Hoi")
        self.assertEqual(a.missing({"phone", "email", "full_name", "motivation"}), ["email", "phone"])

    def test_dict_round_trip_ignores_unknown(self) -> None:
        a = Applicant(full_name="Zoë", household_size=2, gross_monthly_income=4200)
        self.assertEqual(Applicant.from_dict({**a.to_dict(), "legacy": "x"}), a)

class TransitionTableTests(unittest.TestCase):
    def test_submitting_can_only_end_submitted_or_unknown(self) -> None:
        self.assertEqual(ALLOWED_TRANSITIONS[SUBMITTING], {SUBMITTED, SUBMISSION_UNKNOWN})
        self.assertEqual(ALLOWED_TRANSITIONS[SUBMITTED], frozenset())

class ApplyConfigTests(unittest.TestCase):
    def test_reads_apply_blocks_only(self) -> None:
        path = Path(self.tmp.name) / "sources.yaml"
        path.write_text(
            "sources:\n"
            "  - {name: a, mode: SCRAPE, min_interval_seconds: 1, max_retries: 0, auto_disable_on_block: true,\n"
            "     apply: {adapter: email, to: x@example.com, subject: 'Re {address}'}}\n"
            "  - {name: b, mode: SCRAPE, min_interval_seconds: 1, max_retries: 0, auto_disable_on_block: true}\n",
            encoding="utf-8",
        )
        configs = load_apply_configs(path)
        self.assertEqual(list(configs), ["a"])
        self.assertEqual(configs["a"], ApplyConfig("a", "email", True, {"to": "x@example.com", "subject": "Re {address}"}))
        self.assertEqual([p.name for p in load_source_policies(path)], ["a", "b"])
```

(`self.tmp` is a `TemporaryDirectory` made in `setUp`, as in the existing tests.)

- [ ] **Step 2: Run them to make sure they fail.** Run `.\.venv\Scripts\python.exe -m pytest tests/test_apply_models.py -q`. Expected: FAIL (`ModuleNotFoundError`).
- [ ] **Step 3: Implement** the two modules as specified above.
- [ ] **Step 4: Run the full suite.** Run `.\.venv\Scripts\python.exe -m pytest tests -q`. Expected: all pass.
- [ ] **Step 5: Commit** with the message "Add application models and per-source apply config".

---

### Task 3: Storage for applicants, accounts and applications

**Files:**
- Modify: `src/storage/sqlite_store.py` (four tables in `_init_db`, explicit busy timeout in `_connect`, `delete_profile` also removes applicant data)
- Create: `src/storage/apply_store.py`
- Test: `tests/test_apply_store.py`

**Interfaces:**
- Consumes: `SecretBox`, `DecryptError` (Task 1); `Applicant`, `SiteAccount`, `Application`, the states, `ALLOWED_TRANSITIONS` and `REOPENABLE` (Task 2).
- Produces: in `SQLiteStore`, `BUSY_TIMEOUT_SECONDS = 10` (passed as `sqlite3.connect(..., timeout=...)`). Tables exactly as in the spec's Storage section:
  - `applicants(profile_id PK, data_encrypted BLOB, updated_at)`
  - `site_accounts(profile_id, site, username_encrypted BLOB, secret_encrypted BLOB, session_encrypted BLOB NULL, updated_at, last_login_ok_at NULL, PK(profile_id, site))`
  - `applications(..., UNIQUE(profile_id, listing_ref))`
  - `application_events(id PK, application_id, at, from_state, to_state, note)`
- Produces: `class InvalidTransitionError(Exception)`. `class ApplyStore(store: SQLiteStore, box: SecretBox)` with:
  - `save_applicant(profile_id: int, applicant: Applicant) -> None`
  - `get_applicant(profile_id: int) -> Applicant | None`: returns `None` when the row is missing or undecryptable, logging a warning with the profile id only.
  - `delete_applicant_data(profile_id: int) -> None`: removes the applicant and all site accounts.
  - `save_account(profile_id: int, account: SiteAccount) -> None`: the username is encrypted on its own. The password, host and port go in one encrypted JSON blob. The session is kept only if passed.
  - `get_account(profile_id: int, site: str) -> SiteAccount | None`: `None` on a missing row or a decrypt failure.
  - `delete_account(profile_id: int, site: str) -> None`
  - `account_sites(profile_id: int) -> set[str]`
  - `save_session(profile_id: int, site: str, session: dict | None) -> None`
  - `create_application(profile_id: int, listing_ref: str, dedupe_key: str, adapter: str, alert_message_id: int | None) -> tuple[Application, bool]`. Inside one `BEGIN IMMEDIATE` transaction:
    - insert a new row as QUEUED and return `(app, True)`;
    - for an existing row in `REOPENABLE`, re-queue it (updating `dedupe_key`, `adapter` and `alert_message_id`, clearing `detail`, writing an event) and return `(app, True)`;
    - otherwise return `(existing, False)` untouched.
  - `get_application(application_id: int) -> Application | None`
  - `transition(application_id: int, to_state: str, detail: str = "", note: str = "") -> Application`: raises `InvalidTransitionError` if `to_state` is not in `ALLOWED_TRANSITIONS[current]`. Sets `submitted_at` on SUBMITTED and writes an `application_events` row.
  - `list_applications(profile_id: int, limit: int = 10) -> list[Application]`: newest `updated_at` first.
  - `list_events(application_id: int) -> list[tuple[str, str, str]]`: `(from_state, to_state, note)` in order.
  - `reconcile_on_start() -> tuple[list[Application], list[Application]]`: every SUBMITTING row becomes SUBMISSION_UNKNOWN with the note "bot restarted during submit". Returns `(now_unknown, still_queued)`.

- [ ] **Step 1: Write failing tests** (temp DB as in `tests/test_sqlite_store_marks.py`; `self.apply = ApplyStore(self.store, SecretBox.from_key(SecretBox.generate_key()))`)

```python
def test_busy_timeout_is_explicit(self):
    with self.store._connect() as c:
        self.assertEqual(c.execute("PRAGMA busy_timeout").fetchone()[0], 10000)

def test_applicant_stored_encrypted(self):
    self.apply.save_applicant(1, Applicant(full_name="Zoë Brühl"))
    raw = sqlite3.connect(self.db_path).execute("SELECT data_encrypted FROM applicants").fetchone()[0]
    self.assertNotIn("Brühl".encode(), raw)
    self.assertEqual(self.apply.get_applicant(1).full_name, "Zoë Brühl")

def test_changed_key_reads_as_missing(self):   # Review Focus 3
    self.apply.save_applicant(1, Applicant(full_name="Zoë"))
    self.apply.save_account(1, SiteAccount("smtp", "me@gmail.com", "pw"))
    other = ApplyStore(self.store, SecretBox.from_key(SecretBox.generate_key()))
    with self.assertLogs("src.storage.apply_store", level="WARNING") as logs:
        self.assertIsNone(other.get_applicant(1))
        self.assertIsNone(other.get_account(1, "smtp"))
    self.assertNotIn("Zoë", "".join(logs.output))

def test_double_create_returns_existing(self):
    first, created = self.apply.create_application(1, "alpha:1", "k", "email", 555)
    second, created_again = self.apply.create_application(1, "alpha:1", "k", "email", 556)
    self.assertTrue(created); self.assertFalse(created_again)
    self.assertEqual((second.id, second.state, second.alert_message_id), (first.id, QUEUED, 555))

def test_failed_application_reopens_on_new_tap(self):
    app, _ = self.apply.create_application(1, "alpha:1", "k", "email", 555)
    self.apply.transition(app.id, FAILED, detail="boom")
    again, created = self.apply.create_application(1, "alpha:1", "k2", "email", 556)
    self.assertEqual((again.id, again.state, again.detail, created), (app.id, QUEUED, "", True))

def test_invalid_transition_raises(self):
    app, _ = self.apply.create_application(1, "alpha:1", "k", "email", None)
    with self.assertRaises(InvalidTransitionError):
        self.apply.transition(app.id, SUBMITTED)

def test_reconcile_marks_inflight_unknown_and_returns_queued(self):
    a, _ = self.apply.create_application(1, "alpha:1", "k", "email", None)
    b, _ = self.apply.create_application(1, "alpha:2", "k", "email", None)
    self.apply.transition(a.id, SUBMITTING)
    unknown, queued = self.apply.reconcile_on_start()
    self.assertEqual(([u.id for u in unknown], [q.id for q in queued]), ([a.id], [b.id]))
    self.assertEqual(self.apply.get_application(a.id).state, SUBMISSION_UNKNOWN)
    self.assertEqual(self.apply.list_events(a.id)[-1], (SUBMITTING, SUBMISSION_UNKNOWN, "bot restarted during submit"))

def test_delete_profile_removes_applicant_and_accounts_keeps_applications(self):
    # create a real profile via self.store.create_profile, save applicant + account + application, delete_profile
    ...  # assert get_applicant/get_account None, get_application still returns the row
```

- [ ] **Step 2: Run them to make sure they fail.** Run `.\.venv\Scripts\python.exe -m pytest tests/test_apply_store.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement** the tables, the busy timeout, the `delete_profile` additions (`DELETE FROM applicants/site_accounts WHERE profile_id = ?`) and `ApplyStore`. Use `store._connect()` for every connection. Each method opens its own connection, like `SQLiteStore`.
- [ ] **Step 4: Run the full suite.** Run `.\.venv\Scripts\python.exe -m pytest tests -q`. Expected: all pass.
- [ ] **Step 5: Commit** with the message "Store applicant data, site accounts and applications".

---

### Task 4: Adapter contract and the application runner

**Files:**
- Create: `src/apply/base.py`, `src/apply/runner.py`, `src/apply/factories.py` (`APPLY_FACTORIES: dict[str, type[ApplyAdapter]] = {}` for now)
- Create: `tests/apply_fakes.py` (`FakeAdapter`, `FakeService`)
- Test: `tests/test_apply_runner.py`

**Interfaces:**
- Consumes: Tasks 2–3.
- Produces: `src/apply/base.py`:
  - `class NeedsUserError(Exception)` and `class ApplyFailedError(Exception)`. Their message is user-facing, with no personal data.
  - `@dataclass(frozen=True) class AdapterOutcome`: `detail: str`, `preview: str | None = None`.
  - `@dataclass class ApplyContext`: `listing: Listing`, `applicant: Applicant`, `account: SiteAccount | None`, `options: dict[str, str]`, `settings: Settings`, `dry_run: bool`, `on_submitting: Callable[[], None]`, `submitting: bool = False`. Method `checkpoint_submitting() -> None` calls `on_submitting()`, then sets `submitting = True`.
  - `class ApplyAdapter(ABC)`:
    - class attributes `name: str`, `account_site: str | None`, `required_fields: frozenset[str]`
    - `__init__(self, settings: Settings)`
    - abstract `apply(self, ctx: ApplyContext) -> AdapterOutcome`

    Contract: in dry-run, return a preview without calling `checkpoint_submitting()`. Otherwise call it immediately before the single irreversible request.
- Produces: `src/apply/runner.py`: `run_application(application_id: int, *, store: SQLiteStore, apply_store: ApplyStore, service: "ApplyService", settings: Settings) -> ApplyResult`. In order:
  1. If the application is missing or not QUEUED, return `ApplyResult(state, "Not queued")` with no changes.
  2. If the listing is missing (`store.get_latest_listing(ref)`), go to FAILED with "Listing no longer stored".
  3. If the profile is missing, or `service.available(source, owner_user_id)` is false, go to FAILED with "Applying isn't available for this site right now".
  4. If the applicant is `None` or `applicant.missing(adapter.required_fields)` is non-empty, go to AWAITING_USER with "Fill in with /applicant: <fields>".
  5. If `adapter.account_site` is set and `apply_store.get_account(...)` is `None`, go to AWAITING_USER with "Link your <site> account with /accounts".
  6. Build the context. `on_submitting` = `apply_store.transition(id, SUBMITTING)`, and `dry_run = settings.apply_dry_run`.
  7. Call `adapter.apply(ctx)` and map the outcome:
     - `NeedsUserError` before the checkpoint → AWAITING_USER with its message.
     - `ApplyFailedError` or any other `Exception` before the checkpoint → FAILED (message, or "Unexpected error (<ExceptionClass>)").
     - Any exception after the checkpoint → SUBMISSION_UNKNOWN with "May or may not have been sent; check the site".
     - A normal return in dry-run → CANCELLED with "Dry run: nothing was sent" and the preview.
     - A normal return with `ctx.submitting` → SUBMITTED with the outcome's detail.
     - A normal return without a checkpoint outside dry-run → FAILED with "Adapter returned without submitting".
  8. Call `service.record_outcome(source, final_state)` and put its return value in `ApplyResult.auto_disabled`.
  9. Log one line: `application_id`, `source`, `adapter`, `state`.

  The runner reads the source from `listing_ref.split(":", 1)[0]` and the adapter from `service.build_adapter(source)`, plus `service.options(source)`.
- Produces: `tests/apply_fakes.py`:
  - `FakeAdapter(ApplyAdapter)` with `behaviour` in {"ok", "needs_user", "fail_before", "fail_after", "no_checkpoint"} and a `calls: int` counter.
  - `FakeService` with `available`, `build_adapter`, `options` and `record_outcome` (which records `(source, state)`).

- [ ] **Step 1: Write failing tests.** One test per mapping row above, plus:

```python
def test_exception_after_checkpoint_is_unknown_and_not_retried(self):
    adapter = FakeAdapter(make_settings(), behaviour="fail_after")
    result = self.run_with(adapter)
    self.assertEqual(result.state, SUBMISSION_UNKNOWN)
    self.assertEqual(adapter.calls, 1)
    states = [e[1] for e in self.apply.list_events(self.app.id)]
    self.assertEqual(states[-2:], [SUBMITTING, SUBMISSION_UNKNOWN])

def test_listing_gone_fails_without_calling_adapter(self):   # Review Focus 2
    self.app = self.apply.create_application(self.profile.id, "alpha:missing", "k", "fake", None)[0]
    adapter = FakeAdapter(make_settings(), behaviour="ok")
    self.assertEqual(self.run_with(adapter), ApplyResult(FAILED, "Listing no longer stored"))
    self.assertEqual(adapter.calls, 0)

def test_dry_run_cancels_with_preview(self):
    result = self.run_with(FakeAdapter(make_settings(), behaviour="ok"), settings=make_settings(apply_dry_run=True))
    self.assertEqual((result.state, result.detail), (CANCELLED, "Dry run: nothing was sent"))
    self.assertIsNotNone(result.preview)

def test_outcome_reported_to_service(self):
    self.run_with(FakeAdapter(make_settings(), behaviour="fail_before"))
    self.assertEqual(self.service.outcomes, [("alpha", FAILED)])
```

- [ ] **Step 2: Run them to make sure they fail.** Run `.\.venv\Scripts\python.exe -m pytest tests/test_apply_runner.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement** `base.py`, `runner.py` and `factories.py` as specified.
- [ ] **Step 4: Run the full suite.** Run `.\.venv\Scripts\python.exe -m pytest tests -q`. Expected: all pass.
- [ ] **Step 5: Commit** with the message "Add apply adapter contract and runner".

---

### Task 5: Email adapter (Gmail SMTP)

**Files:**
- Create: `src/apply/sites/__init__.py`, `src/apply/sites/email.py`
- Modify: `src/apply/factories.py` (register `"email": EmailAdapter`)
- Test: `tests/test_apply_email.py`

**Interfaces:**
- Consumes: Task 4's base and Task 2's models.
- Produces: `class EmailAdapter(ApplyAdapter)` with `name = "email"`, `account_site = SMTP_SITE` and `required_fields = frozenset({"full_name", "email", "phone", "motivation"})`. Also:
  - `render_application_email(listing: Listing, applicant: Applicant, sender: str, options: Mapping[str, str]) -> EmailMessage`
  - `listing_placeholders(listing: Listing) -> dict[str, str]`, with keys:
    - `address`: `street house_number` from `raw_features`, else the listing title
    - `price`: `€900` or `""`
    - `link`, `title`, `city`
  - `mask_preview(text: str, applicant: Applicant) -> str`: replaces the applicant's email, phone, date of birth and income values with `•••`.
  - `check_smtp_login(account: SiteAccount, timeout: int) -> None`: connect, STARTTLS, login, quit. Raises `NeedsUserError` on `SMTPAuthenticationError` and `ApplyFailedError` on other `SMTPException`/`OSError`.
- Email shape:
  - `From: formataddr((full_name, sender))`, `To: options["to"]`, `Reply-To: applicant.email`.
  - `Subject` = `options.get("subject", "Reactie op {address}")`, filled with the placeholders, where unknown keys render as `""`.
  - Body, in Dutch: the applicant's `motivation` filled with the same placeholders, then a details block with these labels in order, each line only when the value is set: `Woning:` (address and price), `Advertentie:` (link), `Naam:`, `Telefoon:`, `E-mail:`, `Geboortedatum:`, `Huishouden:` (`N personen`, or `1 persoon`), `Werk:` (employment type and employer), `Bruto maandinkomen (huishouden): € N`. Then the `signature`.
- `apply()`:
  1. Render the message.
  2. If `ctx.dry_run`, return `AdapterOutcome("Dry run", preview=mask_preview(str(body), applicant))`.
  3. Otherwise run `smtplib.SMTP(host or GMAIL_HOST, port or GMAIL_PORT, timeout=settings.request_timeout_seconds)`, then `starttls(context=ssl.create_default_context())`, then `login`. Errors map as in `check_smtp_login`.
  4. `ctx.checkpoint_submitting()`.
  5. Call `send_message(msg, to_addrs=[options["to"], sender])` **once**. The sender's copy is the user's record.
  6. `quit()` in `finally`, ignoring errors. Return `AdapterOutcome("Email sent to <to>")`.

- [ ] **Step 1: Write failing tests**

```python
def test_unicode_and_address_fallback(self):   # Review Focus 5
    listing = make_listing(title="Laan van Meerdervoort ë 1", raw_features={})
    msg = render_application_email(listing, APPLICANT_ZOE, "me@gmail.com", {"to": "info@thres.nl"})
    self.assertEqual(msg["Subject"], "Reactie op Laan van Meerdervoort ë 1")
    body = msg.get_content()
    self.assertIn("Naam: Zoë Brühl", body)
    self.assertIn("Bruto maandinkomen (huishouden): € 4200", body)
    self.assertEqual(msg["Reply-To"], "zoe@example.com")
    msg.as_bytes()  # must not raise

def test_motivation_placeholders_filled_unknown_blank(self):
    a = replace(APPLICANT_ZOE, motivation="Graag {address} voor {price} {nope}")
    body = render_application_email(make_listing(raw_features={"street": "Spui", "house_number": "1"}), a, "me@gmail.com", {"to": "x@y.nl"}).get_content()
    self.assertIn("Graag Spui 1 voor €900 ", body)

def test_send_once_then_timeout_is_unknown(self):   # never-retry rule
    with patch("src.apply.sites.email.smtplib.SMTP") as smtp_cls:
        smtp = smtp_cls.return_value
        smtp.send_message.side_effect = TimeoutError()
        result = self.run_email_application()          # runs run_application with EmailAdapter
    self.assertEqual(result.state, SUBMISSION_UNKNOWN)
    self.assertEqual(smtp.send_message.call_count, 1)

def test_auth_failure_needs_user_and_nothing_sent(self):
    with patch("src.apply.sites.email.smtplib.SMTP") as smtp_cls:
        smtp_cls.return_value.login.side_effect = smtplib.SMTPAuthenticationError(535, b"no")
        result = self.run_email_application()
    self.assertEqual(result.state, AWAITING_USER)
    smtp_cls.return_value.send_message.assert_not_called()

def test_success_sends_copy_to_sender(self):
    with patch("src.apply.sites.email.smtplib.SMTP") as smtp_cls:
        result = self.run_email_application()
    self.assertEqual(result.state, SUBMITTED)
    self.assertEqual(smtp_cls.return_value.send_message.call_args.kwargs["to_addrs"], ["info@thres.nl", "me@gmail.com"])

def test_dry_run_preview_masks_personal_values(self):
    ...  # preview contains "Naam: Zoë Brühl" but not the phone, email, birth date or "4200"
```

- [ ] **Step 2: Run them to make sure they fail.** Run `.\.venv\Scripts\python.exe -m pytest tests/test_apply_email.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement** `src/apply/sites/email.py` and register the adapter.
- [ ] **Step 4: Run the full suite.** Run `.\.venv\Scripts\python.exe -m pytest tests -q`. Expected: all pass.
- [ ] **Step 5: Commit** with the message "Add email apply adapter for Gmail SMTP".

---

### Task 6: ApplyService and ApplyWorker

**Files:**
- Create: `src/apply/service.py`, `src/apply/worker.py`
- Test: `tests/test_apply_service.py`, `tests/test_apply_worker.py`

**Interfaces:**
- Consumes: Tasks 1–5.
- Produces: `class ApplyService` with:
  - `__init__(self, settings: Settings, store: SQLiteStore, configs: dict[str, ApplyConfig], factories: dict[str, type[ApplyAdapter]], box: SecretBox | None)`
  - `from_settings(settings, store) -> ApplyService` (classmethod). It loads `load_apply_configs(REGISTRY_FILE)` and `APPLY_FACTORIES`. It builds the box from `settings.apply_secret_key`; if `apply_enabled` is set and the key is invalid, it logs a warning and leaves `box=None`.
  - `box: SecretBox | None`
  - `enabled -> bool` (property): `settings.apply_enabled and box is not None`
  - `disabled_reason() -> str | None`, which returns one of:
    - "Applying is switched off (APPLY_ENABLED)."
    - "APPLY_SECRET_KEY is missing or invalid."
    - `None`
  - `user_allowed(user_id: int) -> bool`
  - `available(source: str, owner_user_id: int) -> bool`: true when enabled, the user is allowed, a config exists with `enabled: true`, its adapter is in the factories, and the source isn't auto-disabled.
  - `build_adapter(source: str) -> ApplyAdapter`
  - `options(source: str) -> dict[str, str]`
  - `adapter_class(source: str) -> type[ApplyAdapter] | None`
  - `configured_sources() -> list[str]`: sources with an `apply:` block whose adapter exists, in YAML order. Used by the `/applicant` "Ready to apply" list and the `/accounts` site list.
  - `record_outcome(source: str, state: str) -> bool`: FAILED adds one to `bot_state["apply_failstreak:<source>"]`, SUBMITTED resets it to 0, other states leave it alone. At `FAILURE_DISABLE_THRESHOLD = 3` it sets `bot_state["apply_disabled:<source>"] = "1"` and returns True. It returns True only on the call that disables.
  - `enable(source: str) -> None`: clears both keys.
  - `status_rows() -> list[tuple[str, str, bool, bool, int]]`: `(source, adapter, yaml_enabled, auto_disabled, failstreak)`.

  Auto-disabled sources are cached in memory, loaded in `__init__`, and updated by `record_outcome`/`enable`. That makes `available()` safe to call on the event loop.
- Produces: `class ApplyWorker` with:
  - `__init__(self, run_job: Callable[[int], ApplyResult], on_result: Callable[[int, ApplyResult], Awaitable[None]])`
  - `enqueue(application_id: int) -> None`
  - `queue_length -> int` (property)
  - `start() -> asyncio.Task`, and `async run() -> None`. The loop takes one id at a time, then `result = await asyncio.to_thread(run_job, id)`, then `await on_result(id, result)`. Exceptions from either are logged (with the id only) and the loop continues.

- [ ] **Step 1: Write failing tests**

```python
def test_available_requires_every_condition(self):   # Review Focus 1 (service side)
    svc = self.service(enabled=True, users=[42], config_enabled=True)
    self.assertTrue(svc.available("thehaguerealestate", 42))
    self.assertFalse(svc.available("thehaguerealestate", 7))
    self.assertFalse(self.service(enabled=False, users=[42]).available("thehaguerealestate", 42))
    self.assertFalse(self.service(enabled=True, users=[42], config_enabled=False).available("thehaguerealestate", 42))
    self.assertFalse(svc.available("vesteda", 42))   # no apply block

def test_three_failures_disable_and_success_resets(self):
    svc = self.service(enabled=True, users=[42])
    self.assertFalse(svc.record_outcome("thehaguerealestate", FAILED))
    svc.record_outcome("thehaguerealestate", SUBMITTED)
    self.assertEqual([svc.record_outcome("thehaguerealestate", FAILED) for _ in range(3)], [False, False, True])
    self.assertFalse(svc.available("thehaguerealestate", 42))
    svc.enable("thehaguerealestate")
    self.assertTrue(svc.available("thehaguerealestate", 42))

def test_awaiting_user_does_not_count(self):
    svc = self.service(enabled=True, users=[42])
    for _ in range(5): svc.record_outcome("thehaguerealestate", AWAITING_USER)
    self.assertTrue(svc.available("thehaguerealestate", 42))

def test_invalid_key_disables_with_reason(self):
    svc = ApplyService.from_settings(make_settings(apply_enabled=True, apply_secret_key="bad"), self.store)
    self.assertFalse(svc.enabled)
    self.assertEqual(svc.disabled_reason(), "APPLY_SECRET_KEY is missing or invalid.")

# tests/test_apply_worker.py (IsolatedAsyncioTestCase)
async def test_jobs_run_in_order_and_survive_errors(self):
    seen = []
    def run_job(i):
        if i == 2: raise RuntimeError("boom")
        return ApplyResult(SUBMITTED, f"ok {i}")
    async def on_result(i, r): seen.append((i, r.state))
    worker = ApplyWorker(run_job, on_result)
    task = worker.start()
    for i in (1, 2, 3): worker.enqueue(i)
    await asyncio.wait_for(self.until(lambda: len(seen) == 2), 2)
    task.cancel()
    self.assertEqual(seen, [(1, SUBMITTED), (3, SUBMITTED)])
```

- [ ] **Step 2: Run them to make sure they fail.** Run `.\.venv\Scripts\python.exe -m pytest tests/test_apply_service.py tests/test_apply_worker.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement** both modules.
- [ ] **Step 4: Run the full suite.** Run `.\.venv\Scripts\python.exe -m pytest tests -q`. Expected: all pass.
- [ ] **Step 5: Commit** with the message "Add apply service with auto-disable and a one-at-a-time worker".

---

### Task 7: The Apply button, result messages and their buttons

**Files:**
- Modify: `src/bot/listing_actions.py` (the `APPLY` action, the regex and `build_listing_view(..., can_apply=False)`)
- Modify: `src/notify/discord_notifier.py`:
  - `ViewFactory = Callable[[Listing, ListingMark | None, Profile], discord.ui.View | None]`; `_send_listing` receives `profile` and passes it to the view factory.
  - `build_listing_embed(..., applied_note: str | None = None)`: the applied footer becomes `f"{label} · {applied_note or 'Applied'}"`.
- Create: `src/bot/apply_actions.py`, `src/bot/apply_embeds.py`
- Test: `tests/test_listing_actions.py`, `tests/test_discord_notifier.py` (update the view-factory test to three arguments), `tests/test_apply_actions.py`

**Interfaces:**
- Consumes: `ApplyService`, `ApplyStore`, `ApplyWorker` and the states (Tasks 2–6). The bot object exposes `bot.apply_service`, `bot.apply_store`, `bot.apply_worker`, `bot.store`, `bot.notifier` and `bot.resolve_channel`. Task 9 wires these up. Tests use `SimpleNamespace`/`MagicMock` bots like `tests/test_listing_actions.py`.
- Produces in `listing_actions.py`:
  - `APPLY = "apply"`, with `BUTTONS[APPLY] = ("Apply", discord.ButtonStyle.primary)`
  - the template `ls:(?P<action>applied|not_interested|undo|apply):(?P<ref>.+)`
  - `build_listing_view(listing, mark, can_apply: bool = False)`: an unmarked listing with `can_apply` shows buttons in the order Apply, Applied, Not interested; otherwise the buttons are as today.
  - The callback routes `apply` to `apply_actions.handle_apply`.
- Produces in `apply_embeds.py` (pure):
  - `STATE_LABELS: dict[str, str]`, with user-facing words such as "Applied", "Needs you", "Failed", "Unclear", "Queued", "Sending", "Dismissed".
  - `build_apply_result_message(application: Application, result: ApplyResult, listing_title: str) -> dict`, returning `{"embed", "view"}`. Buttons per state:
    - FAILED or AWAITING_USER: **Retry** and **Dismiss**
    - SUBMISSION_UNKNOWN: **It was sent** and **It wasn't, retry**
    - CANCELLED: shows the preview, if any, in a code block truncated to 1000 characters
    - SUBMITTED: no buttons
  - `build_applications_embed(rows: list[tuple[Application, str]]) -> discord.Embed`, where each row is the application and the listing title.
- Produces in `apply_actions.py`:
  - `ApplicationButton(DynamicItem)` with template `ap:(?P<action>retry|sent|notsent|dismiss):(?P<id>\d+)`
  - `async handle_apply(bot, interaction, listing_ref: str) -> None`:
    1. `defer(ephemeral=True, thinking=True)`.
    2. If the owner check fails (`owns_alert_channel`), reply "These buttons only work for the owner of this channel." and stop.
    3. If `bot.apply_service.available(source, user)` is false, reply "Applying isn't available for this site right now." and stop.
    4. If the listing is missing, reply "This listing is no longer stored." and stop.
    5. If setup is incomplete, reply "Set up first: …" (listing missing applicant fields with `/applicant`, or a missing account with `/accounts`) and stop.
    6. Run `create_application(..., alert_message_id=interaction.message.id)`. If it wasn't created, reply "Already <label> for this listing." Otherwise enqueue and reply "Applying… I'll post the result under the alert."
  - `async post_apply_result(bot, application_id: int, result: ApplyResult) -> None`: reply to the alert message (`channel.fetch_message(alert_message_id)`, then `message.reply`), falling back to `channel.send`. Then:
    - on SUBMITTED, `set_mark(APPLIED)`, edit the alert with `build_listing_embed(listing, evaluate_listing(listing, profile), mark, applied_note="Applied by bot")` and `build_listing_view(listing, mark)`, then pin it (reusing the `sync_pin` logic);
    - if `result.auto_disabled`, notify ops off-loop with `[APPLY_DISABLED] <source> after 3 failures; /apply-adapters to re-enable`;
    - on FAILED, notify ops with `[APPLY_FAILED] <source> application=<id>: <detail>`.

    Ops text never contains applicant values.
  - `async handle_application_button(bot, interaction, action: str, application_id: int) -> None`: defer, check the owner (`application.profile_id == profile.id`), then:
    - `retry` (from FAILED or AWAITING_USER) and `notsent` (from SUBMISSION_UNKNOWN): transition to QUEUED and enqueue;
    - `sent`: transition to SUBMITTED, then the same mark, restyle and pin as above;
    - `dismiss`: transition to CANCELLED.

    It catches `InvalidTransitionError` with "This application has already moved on." Then it edits the result message so its buttons are gone.

- [ ] **Step 1: Write failing tests**

```python
# test_listing_actions.py
def test_can_apply_adds_apply_first(self):
    view = build_listing_view(make_listing(), None, can_apply=True)
    self.assertEqual(custom_ids(view), ["ls:apply:alpha:1", "ls:applied:alpha:1", "ls:not_interested:alpha:1"])

def test_marked_listing_never_shows_apply(self):
    view = build_listing_view(make_listing(), ListingMark(APPLIED, "2026-10-06T00:00:00+00:00"), can_apply=True)
    self.assertEqual(custom_ids(view), ["ls:undo:alpha:1"])

def test_old_custom_ids_still_match(self):   # must-not-change
    ...  # existing test_template_matches_every_action extended with APPLY; "ls:maybe:alpha:1" still None

# test_apply_actions.py
def test_tap_refused_when_owner_no_longer_allowed(self):   # Review Focus 1
    self.bot.apply_service = self.service(users=[])          # owner 42 removed
    self.tap("alpha:1")
    self.assert_ephemeral("Applying isn't available for this site right now.")
    self.assertEqual(self.bot.apply_worker.enqueued, [])

def test_tap_refused_when_source_auto_disabled(self): ...  # same assertions

def test_tap_on_unknown_listing(self):   # Review Focus 2
    self.tap("alpha:gone")
    self.assert_ephemeral("This listing is no longer stored.")

def test_tap_missing_setup_lists_what_to_do(self):
    self.tap("alpha:1")   # no applicant saved
    text = self.last_ephemeral()
    self.assertIn("/applicant", text); self.assertIn("/accounts", text)

def test_double_tap_queues_once(self):
    self.ready_user(); self.tap("alpha:1"); self.tap("alpha:1")
    self.assertEqual(len(self.bot.apply_worker.enqueued), 1)
    self.assertIn("Already", self.last_ephemeral())

def test_submitted_result_marks_restyles_and_pins_alert(self):
    ...  # post_apply_result with SUBMITTED: mark APPLIED stored, alert.edit embed footer endswith "· Applied by bot", alert.pin awaited

def test_unknown_result_offers_sent_and_retry(self):
    msg = build_apply_result_message(self.app_in(SUBMISSION_UNKNOWN), ApplyResult(SUBMISSION_UNKNOWN, "x"), "T")
    self.assertEqual([c.custom_id for c in msg["view"].children], [f"ap:sent:{self.app.id}", f"ap:notsent:{self.app.id}"])

def test_failed_result_posts_ops_without_personal_data(self): ...
```

- [ ] **Step 2: Run them to make sure they fail.** Run `.\.venv\Scripts\python.exe -m pytest tests/test_listing_actions.py tests/test_apply_actions.py tests/test_discord_notifier.py -q`. Expected: the new tests FAIL.
- [ ] **Step 3: Implement** the changes and the two new modules.
- [ ] **Step 4: Run the full suite.** Run `.\.venv\Scripts\python.exe -m pytest tests -q`. Expected: all pass, including the existing listing-action and notifier tests.
- [ ] **Step 5: Commit** with the message "Add Apply button and application result messages".

---

### Task 8: `/applicant` and `/accounts` panels

**Files:**
- Create: `src/bot/apply_checks.py` (pure parsing), `src/bot/applicant_views.py`, `src/bot/account_views.py`
- Test: `tests/test_apply_checks.py`, `tests/test_applicant_views.py`

**Interfaces:**
- Consumes: `ApplyStore`, `ApplyService`, `Applicant`, `SiteAccount`, `check_smtp_login` and `GMAIL_HOST/PORT`.
- Produces in `apply_checks.py`. Each raises `ValueError` with a user-facing message:
  - `parse_income(text: str) -> int`: accepts `4200`, `€ 4.200`, `4,200`, `4.200,50` and `4200.50`, keeping whole euros. Must be 1–100000.
  - `parse_household(text: str) -> int`: 1–12.
  - `parse_birth_date(text: str) -> str`: accepts `dd-mm-yyyy`, `dd/mm/yyyy` or `yyyy-mm-dd` and returns ISO. The age must be 16–110.
  - `validate_email(text: str) -> str`: stripped; exactly one `@` and a dot in the domain.
  - `normalize_app_password(text: str) -> str`: removes all whitespace. Must be 16 characters.
  - `mask(value: str | None) -> str`: shows the first character, then `•••`.
- Produces in `applicant_views.py`:
  - `applicant_panel_message(bot, profile, applicant: Applicant | None) -> dict`. The embed shows each field masked, and the "Ready to apply" sites, computed from `bot.apply_service.configured_sources()` where `applicant.missing(required)` is empty and any needed account is linked.
  - `ApplicantPanel(OwnerView)` with buttons **Personal**, **Situation**, **Motivation** and **Delete my applicant data**.
  - The modals:
    - `PersonalModal`: full_name, email, phone, date_of_birth, current_city
    - `SituationModal`: household_size, employment_type, employer, gross_monthly_income
    - `MotivationModal`: motivation (paragraph, max 1500, with the hint "Use {address}, {price}, {link}") and signature (paragraph, max 300)

    Each modal is prefilled from the current applicant, saves with `asyncio.to_thread(apply_store.save_applicant, ...)`, and re-renders the panel.
  - The delete button asks for confirmation, then calls `delete_applicant_data`.
- Produces in `account_views.py`:
  - `accounts_panel_message(bot, profile) -> dict`, listing "Email (Gmail)" plus every `account_site` of the configured adapters other than SMTP, each with linked or not linked.
  - `AccountsPanel(OwnerView)` with **Link email** / **Remove email** (and the same per portal site, once such adapters exist).
  - `SmtpModal`: the Gmail address and app password. Host and port default to Gmail.
  - On submit: `normalize_app_password`, then `await asyncio.to_thread(check_smtp_login, account, settings.request_timeout_seconds)`. Only on success is the account saved, with the reply "Email linked." Otherwise the reply is the error message. The password is never echoed.

- [ ] **Step 1: Write failing tests**

```python
def test_parse_income_formats(self):
    for text in ("4200", "€ 4.200", "4,200", "4.200,50", "4200.50"):
        self.assertEqual(parse_income(text), 4200)
    for bad in ("", "abc", "0", "200000"):
        with self.assertRaises(ValueError): parse_income(bad)

def test_app_password_spaces_removed(self):   # Review Focus 4
    self.assertEqual(normalize_app_password(" abcd efgh ijkl mnop "), "abcdefghijklmnop")
    with self.assertRaises(ValueError): normalize_app_password("short")

def test_birth_date_formats(self):
    self.assertEqual(parse_birth_date("03-02-1995"), "1995-02-03")
    self.assertEqual(parse_birth_date("1995-02-03"), "1995-02-03")

# test_applicant_views.py (pattern of tests/test_profile_views.py)
async def test_personal_modal_saves_and_masks(self): ...
async def test_smtp_modal_saves_only_after_successful_login(self):
    with patch("src.bot.account_views.check_smtp_login", side_effect=NeedsUserError("Gmail refused the login.")):
        await modal.on_submit(interaction)
    self.assertIsNone(self.apply_store.get_account(self.profile.id, "smtp"))
async def test_delete_removes_applicant_and_accounts(self): ...
```

- [ ] **Step 2: Run them to make sure they fail.** Run `.\.venv\Scripts\python.exe -m pytest tests/test_apply_checks.py tests/test_applicant_views.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement** the three modules. Follow `profile_views.py` for `OwnerView`, timeouts and re-rendering.
- [ ] **Step 4: Run the full suite.** Run `.\.venv\Scripts\python.exe -m pytest tests -q`. Expected: all pass.
- [ ] **Step 5: Commit** with the message "Add /applicant and /accounts panels".

---

### Task 9: Commands, status line and bot wiring

**Files:**
- Modify: `src/bot/client.py`, `src/bot/commands.py`, `src/bot/embeds.py` (`build_status_embed(..., apply_line: str | None = None)` adds an "Applying" field when given)
- Test: `tests/test_bot_client.py`, `tests/test_bot_helpers.py`

**Interfaces:**
- Consumes: everything above.
- Produces in `HuurBot`:
  - In `__init__`:
    - `self.apply_service = ApplyService.from_settings(settings, store)`
    - `self.apply_store = ApplyStore(store, self.apply_service.box) if self.apply_service.box else None`
    - `self.apply_worker = ApplyWorker(self._run_apply_job, self._on_apply_result)`
  - `listing_view(listing, mark, profile) -> discord.ui.View | None` returns `build_listing_view(listing, mark, can_apply=self.apply_service.available(listing.source_site, profile.owner_user_id))`. It is passed as the notifier's `view_factory`.
  - `_run_apply_job(application_id) -> ApplyResult` calls `run_application(...)`. `_on_apply_result` awaits `post_apply_result`.
  - `setup_hook` also calls `add_dynamic_items(ApplicationButton)`.
  - `on_ready`, when `apply_service.enabled`:
    1. Run `reconcile_on_start` in a thread.
    2. Post a SUBMISSION_UNKNOWN result message for each `now_unknown` (detail "Bot restarted while sending; check the site").
    3. Enqueue each `still_queued`.
    4. `apply_worker.start()`.
- Produces in `commands.py`, where every handler defers first:
  - `/applicant` and `/accounts`:
    - if `apply_service.disabled_reason()` is set, reply with it;
    - if the user isn't allowed, reply "Applying isn't switched on for you.";
    - if there's no profile, reply with the existing no-profile embed;
    - otherwise open the panel.
  - `/applications`: the caller's `list_applications(profile.id, 10)` via `build_applications_embed`, ephemeral.
  - `/apply-adapters` (control): optional `enable: str` (a source name). Without it, list `status_rows()`. With it, `apply_service.enable(source)` and confirm. Unknown source → an error listing the known ones.
  - `/status` passes `apply_line`: "On · queue N", "Off (<reason>)" or "Dry run · queue N".

- [ ] **Step 1: Write failing tests**

```python
def test_listing_view_uses_service_availability(self):
    bot = self.make_bot(apply_enabled=True, users=[42], apply_block=True)
    view = bot.listing_view(make_listing(source_site="thehaguerealestate"), None, make_profile(owner_user_id=42))
    self.assertEqual(view.children[0].custom_id, "ls:apply:thehaguerealestate:1")
    self.assertEqual(len(bot.listing_view(make_listing(), None, make_profile(owner_user_id=7)).children), 2)

async def test_on_ready_reconciles_before_starting_worker(self): ...
def test_status_embed_shows_apply_line(self): ...
def test_apply_off_by_default_keeps_bot_unchanged(self):
    bot = self.make_bot()
    self.assertFalse(bot.apply_service.enabled)
    self.assertIsNone(bot.apply_store)
```

- [ ] **Step 2: Run them to make sure they fail.** Run `.\.venv\Scripts\python.exe -m pytest tests/test_bot_client.py tests/test_bot_helpers.py -q`. Expected: the new tests FAIL.
- [ ] **Step 3: Implement** the wiring and commands.
- [ ] **Step 4: Run the full suite.** Run `.\.venv\Scripts\python.exe -m pytest tests -q`. Expected: all pass.
- [ ] **Step 5: Local smoke test.** Run `.\.venv\Scripts\python.exe -m src.bot` against the test guild with `APPLY_ENABLED=true`, `APPLY_DRY_RUN=true`, your id in `APPLY_USER_IDS` and a generated key. Check that:
  - `/applicant` and `/accounts` open;
  - linking Gmail with a real app password says "Email linked.";
  - `/status` shows "Dry run · queue 0".
- [ ] **Step 6: Commit** with the message "Wire applying into the bot with /applicant, /accounts, /applications".

---

### Task 10: Docs and going live for The Hague Real Estate

**Files:**
- Modify: `src/config/sources.yaml`, `CLAUDE.md` (an "Applying" bullet under Architecture, plus the commands), `docs/deploy_portainer.md` (the new variables, key generation and keeping the key safe)

- [ ] **Step 1: Recon, done together with the user.** Confirm how The Hague Real Estate takes registrations. Their public page `https://www.thehaguerealestate.nl/werkwijze-en-selectieprocedure` says by email to `info@thres.nl`. Check whether a current listing page shows a different address or a form. **If it's a form, stop here and tell the user**: THRE then needs its own adapter (a new small plan), and nothing below applies.
- [ ] **Step 2: Add the apply block** under `thehaguerealestate` in `sources.yaml`:

```yaml
    apply:
      adapter: email
      enabled: true
      to: info@thres.nl
      subject: "Inschrijving bezichtiging {address}"
```

  Add a test in `tests/test_apply_models.py` that loads the real `src/config/sources.yaml` and asserts that THRE's config has adapter `email` and `to` set to `info@thres.nl`.
- [ ] **Step 3: Update docs.**
  - The CLAUDE.md bullet covers: `src/apply/`, the runner owning final states, the never-retry rule, `APPLY_*` settings and the `apply:` block in `sources.yaml`.
  - The Portainer doc covers the four variables and the key-generation command.
- [ ] **Step 4: Run the full suite.** Run `.\.venv\Scripts\python.exe -m pytest tests -q`. Expected: all pass.
- [ ] **Step 5: Commit** with the message "Enable email applying for The Hague Real Estate".
- [ ] **Step 6: Deploy dry run (the user does this in Portainer).** Set `APPLY_ENABLED=true`, `APPLY_DRY_RUN=true`, `APPLY_USER_IDS=<your id>` and `APPLY_SECRET_KEY`, then push to `main` to redeploy. Fill in `/applicant`, link Gmail in `/accounts`, and press Apply on a THRE alert. Expected: a "Dry run: nothing was sent" reply whose preview reads correctly.
- [ ] **Step 7: Watched first real application.** Set `APPLY_DRY_RUN=false` and redeploy. Press Apply on a THRE listing you actually want. Expected:
  - the reply "Applied ✓",
  - the alert restyled with "Applied by bot" and pinned,
  - the email in Gmail's Sent folder, with a copy in the inbox.

---

## Not in this plan

- The quick fixes (Wobeco paging and filters, `auto_disable_on_block`, `source_runs` growth) are a separate small plan and go first.
- Portal adapters (Vesteda, MVGM/IkWilhuren, NRW) each get a plan after their recon session.
