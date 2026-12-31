from __future__ import annotations

import logging
import sqlite3
from contextlib import contextmanager
from typing import Iterator

from src.apply.crypto import DecryptError, SecretBox
from src.apply.models import (
    ALLOWED_TRANSITIONS,
    QUEUED,
    REOPENABLE,
    SUBMITTED,
    SUBMITTING,
    SUBMISSION_UNKNOWN,
    Applicant,
    Application,
    SiteAccount,
)
from src.storage.sqlite_store import SQLiteStore, _utc_now

logger = logging.getLogger(__name__)

APPLICATION_COLUMNS = (
    "id, profile_id, listing_ref, dedupe_key, adapter, state, detail, "
    "alert_message_id, created_at, updated_at, submitted_at"
)


class InvalidTransitionError(Exception):
    pass


def _application(row: sqlite3.Row) -> Application:
    return Application(
        id=row["id"],
        profile_id=row["profile_id"],
        listing_ref=row["listing_ref"],
        dedupe_key=row["dedupe_key"],
        adapter=row["adapter"],
        state=row["state"],
        detail=row["detail"],
        alert_message_id=row["alert_message_id"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        submitted_at=row["submitted_at"],
    )


class ApplyStore:
    """Applicant data, site accounts and applications. Personal fields are encrypted."""

    def __init__(self, store: SQLiteStore, box: SecretBox) -> None:
        self.store = store
        self.box = box

    @contextmanager
    def _immediate(self) -> Iterator[sqlite3.Connection]:
        """One write transaction that takes the write lock up front."""
        connection = self.store._connect()
        connection.isolation_level = None  # manual transaction control
        try:
            connection.execute("BEGIN IMMEDIATE")
            try:
                yield connection
            except BaseException:
                connection.execute("ROLLBACK")
                raise
            connection.execute("COMMIT")
        finally:
            connection.close()

    # Applicant

    def save_applicant(self, profile_id: int, applicant: Applicant) -> None:
        blob = self.box.encrypt_json(applicant.to_dict())
        with self.store._connect() as connection:
            connection.execute(
                """
                INSERT INTO applicants (profile_id, data_encrypted, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(profile_id) DO UPDATE SET
                    data_encrypted = excluded.data_encrypted,
                    updated_at = excluded.updated_at
                """,
                (profile_id, blob, _utc_now()),
            )

    def get_applicant(self, profile_id: int) -> Applicant | None:
        with self.store._connect() as connection:
            row = connection.execute(
                "SELECT data_encrypted FROM applicants WHERE profile_id = ?", (profile_id,)
            ).fetchone()
        if row is None:
            return None
        try:
            return Applicant.from_dict(self.box.decrypt_json(row["data_encrypted"]))
        except DecryptError:
            logger.warning("Applicant data for profile %s cannot be decrypted", profile_id)
            return None

    def delete_applicant_data(self, profile_id: int) -> None:
        with self.store._connect() as connection:
            connection.execute("DELETE FROM applicants WHERE profile_id = ?", (profile_id,))
            connection.execute("DELETE FROM site_accounts WHERE profile_id = ?", (profile_id,))

    # Site accounts

    def save_account(self, profile_id: int, account: SiteAccount) -> None:
        username = self.box.encrypt_json({"username": account.username})
        secret = self.box.encrypt_json(
            {"password": account.password, "host": account.host, "port": account.port}
        )
        session = None if account.session is None else self.box.encrypt_json(account.session)
        with self.store._connect() as connection:
            connection.execute(
                """
                INSERT INTO site_accounts
                    (profile_id, site, username_encrypted, secret_encrypted, session_encrypted, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(profile_id, site) DO UPDATE SET
                    username_encrypted = excluded.username_encrypted,
                    secret_encrypted = excluded.secret_encrypted,
                    session_encrypted = excluded.session_encrypted,
                    updated_at = excluded.updated_at
                """,
                (profile_id, account.site, username, secret, session, _utc_now()),
            )

    def get_account(self, profile_id: int, site: str) -> SiteAccount | None:
        with self.store._connect() as connection:
            row = connection.execute(
                """
                SELECT username_encrypted, secret_encrypted, session_encrypted
                FROM site_accounts WHERE profile_id = ? AND site = ?
                """,
                (profile_id, site),
            ).fetchone()
        if row is None:
            return None
        try:
            username = self.box.decrypt_json(row["username_encrypted"])["username"]
            secret = self.box.decrypt_json(row["secret_encrypted"])
            session = (
                None
                if row["session_encrypted"] is None
                else self.box.decrypt_json(row["session_encrypted"])
            )
        except DecryptError:
            logger.warning("Account %s for profile %s cannot be decrypted", site, profile_id)
            return None
        return SiteAccount(
            site=site,
            username=username,
            password=secret["password"],
            host=secret.get("host"),
            port=secret.get("port"),
            session=session,
        )

    def delete_account(self, profile_id: int, site: str) -> None:
        with self.store._connect() as connection:
            connection.execute(
                "DELETE FROM site_accounts WHERE profile_id = ? AND site = ?", (profile_id, site)
            )

    def account_sites(self, profile_id: int) -> set[str]:
        with self.store._connect() as connection:
            rows = connection.execute(
                "SELECT site FROM site_accounts WHERE profile_id = ?", (profile_id,)
            ).fetchall()
        return {row["site"] for row in rows}

    def save_session(self, profile_id: int, site: str, session: dict | None) -> None:
        blob = None if session is None else self.box.encrypt_json(session)
        with self.store._connect() as connection:
            connection.execute(
                "UPDATE site_accounts SET session_encrypted = ?, updated_at = ? "
                "WHERE profile_id = ? AND site = ?",
                (blob, _utc_now(), profile_id, site),
            )

    # Applications

    @staticmethod
    def _event(
        connection: sqlite3.Connection, application_id: int, from_state: str, to_state: str, note: str
    ) -> None:
        connection.execute(
            "INSERT INTO application_events (application_id, at, from_state, to_state, note) "
            "VALUES (?, ?, ?, ?, ?)",
            (application_id, _utc_now(), from_state, to_state, note),
        )

    @staticmethod
    def _fetch(connection: sqlite3.Connection, application_id: int) -> Application | None:
        row = connection.execute(
            f"SELECT {APPLICATION_COLUMNS} FROM applications WHERE id = ?", (application_id,)
        ).fetchone()
        return None if row is None else _application(row)

    def create_application(
        self,
        profile_id: int,
        listing_ref: str,
        dedupe_key: str,
        adapter: str,
        alert_message_id: int | None,
    ) -> tuple[Application, bool]:
        now = _utc_now()
        with self._immediate() as connection:
            row = connection.execute(
                f"SELECT {APPLICATION_COLUMNS} FROM applications "
                "WHERE profile_id = ? AND listing_ref = ?",
                (profile_id, listing_ref),
            ).fetchone()
            if row is None:
                cursor = connection.execute(
                    """
                    INSERT INTO applications
                        (profile_id, listing_ref, dedupe_key, adapter, state, detail,
                         alert_message_id, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, '', ?, ?, ?)
                    """,
                    (profile_id, listing_ref, dedupe_key, adapter, QUEUED, alert_message_id, now, now),
                )
                self._event(connection, cursor.lastrowid, "", QUEUED, "created")
                return self._fetch(connection, cursor.lastrowid), True
            existing = _application(row)
            if existing.state not in REOPENABLE:
                return existing, False
            connection.execute(
                """
                UPDATE applications
                SET state = ?, detail = '', dedupe_key = ?, adapter = ?,
                    alert_message_id = ?, updated_at = ?
                WHERE id = ?
                """,
                (QUEUED, dedupe_key, adapter, alert_message_id, now, existing.id),
            )
            self._event(connection, existing.id, existing.state, QUEUED, "reopened")
            return self._fetch(connection, existing.id), True

    def get_application(self, application_id: int) -> Application | None:
        with self.store._connect() as connection:
            return self._fetch(connection, application_id)

    def transition(
        self, application_id: int, to_state: str, detail: str = "", note: str = ""
    ) -> Application:
        with self._immediate() as connection:
            current = self._fetch(connection, application_id)
            if current is None:
                raise InvalidTransitionError(f"application {application_id} does not exist")
            if to_state not in ALLOWED_TRANSITIONS.get(current.state, frozenset()):
                raise InvalidTransitionError(
                    f"application {application_id}: {current.state} -> {to_state} is not allowed"
                )
            now = _utc_now()
            connection.execute(
                "UPDATE applications SET state = ?, detail = ?, updated_at = ?, "
                "submitted_at = CASE WHEN ? THEN ? ELSE submitted_at END WHERE id = ?",
                (to_state, detail, now, to_state == SUBMITTED, now, application_id),
            )
            self._event(connection, application_id, current.state, to_state, note)
            return self._fetch(connection, application_id)

    def list_applications(self, profile_id: int, limit: int = 10) -> list[Application]:
        with self.store._connect() as connection:
            rows = connection.execute(
                f"SELECT {APPLICATION_COLUMNS} FROM applications WHERE profile_id = ? "
                "ORDER BY updated_at DESC, id DESC LIMIT ?",
                (profile_id, limit),
            ).fetchall()
        return [_application(row) for row in rows]

    def list_events(self, application_id: int) -> list[tuple[str, str, str]]:
        with self.store._connect() as connection:
            rows = connection.execute(
                "SELECT from_state, to_state, note FROM application_events "
                "WHERE application_id = ? ORDER BY id",
                (application_id,),
            ).fetchall()
        return [(row["from_state"], row["to_state"], row["note"]) for row in rows]

    def reconcile_on_start(self) -> tuple[list[Application], list[Application]]:
        """Mark submits interrupted by a restart as unknown; return them and the queue."""
        with self._immediate() as connection:
            ids = [
                row["id"]
                for row in connection.execute(
                    "SELECT id FROM applications WHERE state = ? ORDER BY id", (SUBMITTING,)
                )
            ]
            now = _utc_now()
            for application_id in ids:
                connection.execute(
                    "UPDATE applications SET state = ?, updated_at = ? WHERE id = ?",
                    (SUBMISSION_UNKNOWN, now, application_id),
                )
                self._event(
                    connection, application_id, SUBMITTING, SUBMISSION_UNKNOWN,
                    "bot restarted during submit",
                )
            unknown = [self._fetch(connection, i) for i in ids]
            queued = [
                _application(row)
                for row in connection.execute(
                    f"SELECT {APPLICATION_COLUMNS} FROM applications WHERE state = ? ORDER BY id",
                    (QUEUED,),
                )
            ]
        return unknown, queued
