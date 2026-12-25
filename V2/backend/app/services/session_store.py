import contextlib
import json
import secrets
import sqlite3
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional, Protocol

from pydantic import ValidationError

from app.core.config import Settings
from app.models.session import DiagnosticSession
from app.services.postgres import PostgresConfigurationError, PostgresDatabase


class SessionStoreError(RuntimeError):
    """Base exception for session persistence errors."""


class SessionNotFoundError(SessionStoreError):
    """Raised when a requested session does not exist."""


class SessionExpiredError(SessionStoreError):
    """Raised when a session has exceeded its TTL."""


class SessionConflictError(SessionStoreError):
    """Raised on concurrent version conflict during update."""


class SessionStoreUnavailableError(SessionStoreError):
    """Raised when the configured session store cannot be initialized or reached."""


def generate_session_id() -> str:
    """Generate a cryptographically unguessable session identifier."""
    return f"sess_{secrets.token_urlsafe(24)}"


class SessionStore(Protocol):
    """Abstract session persistence interface."""

    def create(self, session: DiagnosticSession) -> DiagnosticSession: ...

    def get(self, session_id: str) -> DiagnosticSession: ...

    def update(
        self, session: DiagnosticSession, expected_version: int
    ) -> DiagnosticSession: ...


class InMemorySessionStore:
    """Thread-safe in-memory session store for local development (single-instance)."""

    def __init__(self, ttl_seconds: int = 86400) -> None:
        self._ttl_seconds = max(1, ttl_seconds)
        self._lock = threading.Lock()
        self._items: dict[str, tuple[str, datetime]] = {}

    def create(self, session: DiagnosticSession) -> DiagnosticSession:
        now = datetime.now(timezone.utc)
        stored = session.model_copy(
            update={"created_at": now, "updated_at": now, "version": 1}
        )
        expires_at = now + timedelta(seconds=self._ttl_seconds)
        payload = stored.model_dump_json()

        with self._lock:
            if stored.session_id in self._items:
                raise SessionConflictError(
                    f"Session '{stored.session_id}' already exists."
                )
            self._items[stored.session_id] = (payload, expires_at)

        return DiagnosticSession.model_validate_json(payload)

    def get(self, session_id: str) -> DiagnosticSession:
        now = datetime.now(timezone.utc)
        with self._lock:
            entry = self._items.get(session_id)
            if entry is None:
                raise SessionNotFoundError("Session not found.")
            payload, expires_at = entry
            if now >= expires_at:
                del self._items[session_id]
                raise SessionExpiredError("Session has expired.")

        return DiagnosticSession.model_validate_json(payload)

    def update(
        self, session: DiagnosticSession, expected_version: int
    ) -> DiagnosticSession:
        now = datetime.now(timezone.utc)
        with self._lock:
            entry = self._items.get(session.session_id)
            if entry is None:
                raise SessionNotFoundError("Session not found.")
            raw_existing, expires_at = entry
            if now >= expires_at:
                del self._items[session.session_id]
                raise SessionExpiredError("Session has expired.")

            current = DiagnosticSession.model_validate_json(raw_existing)
            if current.version != expected_version:
                raise SessionConflictError(
                    f"Concurrent session update conflict (expected version {expected_version}, "
                    f"found {current.version})."
                )

            updated = session.model_copy(
                update={
                    "version": expected_version + 1,
                    "updated_at": now,
                }
            )
            new_payload = updated.model_dump_json()
            new_expires = now + timedelta(seconds=self._ttl_seconds)
            self._items[session.session_id] = (new_payload, new_expires)

        return DiagnosticSession.model_validate_json(new_payload)


class FirestoreSessionStore:
    """Firestore-backed session store using Application Default Credentials."""

    def __init__(
        self,
        collection_name: str,
        ttl_seconds: int = 86400,
        max_doc_bytes: int = 900_000,
        client: Optional[Any] = None,
    ) -> None:
        self._collection_name = collection_name
        self._ttl_seconds = max(1, ttl_seconds)
        self._max_doc_bytes = max_doc_bytes

        if client is not None:
            self._client = client
        else:
            try:
                from google.cloud import firestore  # type: ignore

                self._client = firestore.Client()
            except Exception as exc:
                raise SessionStoreUnavailableError(
                    "Firestore session store is configured but unavailable."
                ) from exc

    def _serialize(self, session: DiagnosticSession, expires_at: datetime) -> dict[str, Any]:
        doc = session.model_dump(mode="json")
        doc["expires_at"] = expires_at
        encoded_size = len(
            json.dumps(doc, default=str, ensure_ascii=False).encode("utf-8")
        )
        if encoded_size > self._max_doc_bytes:
            raise SessionStoreError(
                f"Session document exceeds maximum allowed size ({encoded_size} > {self._max_doc_bytes} bytes)."
            )
        return doc

    @staticmethod
    def _deserialize(data: dict[str, Any]) -> tuple[DiagnosticSession, Optional[datetime]]:
        raw_exp = data.get("expires_at")
        expires_at: Optional[datetime] = None
        if isinstance(raw_exp, datetime):
            expires_at = (
                raw_exp if raw_exp.tzinfo is not None else raw_exp.replace(tzinfo=timezone.utc)
            )
        elif isinstance(raw_exp, str):
            parsed = datetime.fromisoformat(raw_exp)
            expires_at = (
                parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=timezone.utc)
            )

        clean_data = {k: v for k, v in data.items() if k != "expires_at"}
        try:
            session = DiagnosticSession.model_validate(clean_data)
        except ValidationError as exc:
            raise SessionStoreError(f"Corrupted session data in Firestore: {exc}") from exc
        return session, expires_at

    def create(self, session: DiagnosticSession) -> DiagnosticSession:
        now = datetime.now(timezone.utc)
        stored = session.model_copy(
            update={"created_at": now, "updated_at": now, "version": 1}
        )
        expires_at = now + timedelta(seconds=self._ttl_seconds)
        doc_data = self._serialize(stored, expires_at)

        try:
            doc_ref = self._client.collection(self._collection_name).document(
                stored.session_id
            )
            doc_ref.create(doc_data)
        except SessionStoreError:
            raise
        except Exception as exc:
            raise SessionStoreUnavailableError(
                f"Failed to create session in Firestore: {type(exc).__name__}"
            ) from exc

        return stored

    def get(self, session_id: str) -> DiagnosticSession:
        now = datetime.now(timezone.utc)
        try:
            doc_ref = self._client.collection(self._collection_name).document(session_id)
            snap = doc_ref.get()
        except Exception as exc:
            raise SessionStoreUnavailableError(
                f"Failed to read session from Firestore: {type(exc).__name__}"
            ) from exc

        if not snap.exists:
            raise SessionNotFoundError("Session not found.")

        data = snap.to_dict() or {}
        session, expires_at = self._deserialize(data)
        if expires_at is not None and now >= expires_at:
            try:
                doc_ref.delete()
            except Exception:
                pass
            raise SessionExpiredError("Session has expired.")

        return session

    def update(
        self, session: DiagnosticSession, expected_version: int
    ) -> DiagnosticSession:
        now = datetime.now(timezone.utc)
        updated = session.model_copy(
            update={"version": expected_version + 1, "updated_at": now}
        )
        expires_at = now + timedelta(seconds=self._ttl_seconds)
        doc_data = self._serialize(updated, expires_at)

        try:
            doc_ref = self._client.collection(self._collection_name).document(
                session.session_id
            )
            snap = doc_ref.get()
            if not snap.exists:
                raise SessionNotFoundError("Session not found.")
            current_data = snap.to_dict() or {}
            current_session, current_exp = self._deserialize(current_data)
            if current_exp is not None and now >= current_exp:
                doc_ref.delete()
                raise SessionExpiredError("Session has expired.")
            if current_session.version != expected_version:
                raise SessionConflictError(
                    f"Concurrent session update conflict (expected version {expected_version}, "
                    f"found {current_session.version})."
                )
            doc_ref.set(doc_data)
        except (SessionNotFoundError, SessionExpiredError, SessionConflictError, SessionStoreError):
            raise
        except Exception as exc:
            raise SessionStoreUnavailableError(
                f"Failed to update session in Firestore: {type(exc).__name__}"
            ) from exc

        return updated


class SqliteSessionStore:
    """Thread-safe SQLite-backed persistent session store for local deployments."""

    def __init__(self, db_path: str, ttl_seconds: int = 86400) -> None:
        self._db_path = db_path
        self._ttl_seconds = max(1, ttl_seconds)
        self._lock = threading.Lock()
        try:
            Path(self._db_path).parent.mkdir(parents=True, exist_ok=True)
            with self._connect() as conn:
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS sessions (
                        session_id TEXT PRIMARY KEY,
                        version INTEGER NOT NULL,
                        payload TEXT NOT NULL,
                        expires_at TEXT NOT NULL
                    )
                    """
                )
                conn.commit()
        except Exception as exc:
            raise SessionStoreUnavailableError(
                f"SQLite session store is unavailable: {type(exc).__name__}"
            ) from exc

    @contextlib.contextmanager
    def _connect(self):
        conn = sqlite3.connect(self._db_path, timeout=10.0)
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            yield conn
        finally:
            conn.close()

    def create(self, session: DiagnosticSession) -> DiagnosticSession:
        now = datetime.now(timezone.utc)
        stored = session.model_copy(
            update={"created_at": now, "updated_at": now, "version": 1}
        )
        expires_at = (now + timedelta(seconds=self._ttl_seconds)).isoformat()
        payload = stored.model_dump_json()

        with self._lock:
            try:
                with self._connect() as conn:
                    existing = conn.execute(
                        "SELECT 1 FROM sessions WHERE session_id = ?",
                        (stored.session_id,),
                    ).fetchone()
                    if existing is not None:
                        raise SessionConflictError(
                            f"Session '{stored.session_id}' already exists."
                        )
                    conn.execute(
                        "INSERT INTO sessions (session_id, version, payload, expires_at) VALUES (?, ?, ?, ?)",
                        (stored.session_id, 1, payload, expires_at),
                    )
                    conn.commit()
            except SessionStoreError:
                raise
            except Exception as exc:
                raise SessionStoreUnavailableError(
                    f"Failed to create session in SQLite: {type(exc).__name__}"
                ) from exc

        return DiagnosticSession.model_validate_json(payload)

    def get(self, session_id: str) -> DiagnosticSession:
        now = datetime.now(timezone.utc)
        with self._lock:
            try:
                with self._connect() as conn:
                    row = conn.execute(
                        "SELECT payload, expires_at FROM sessions WHERE session_id = ?",
                        (session_id,),
                    ).fetchone()
                    if row is None:
                        raise SessionNotFoundError("Session not found.")
                    payload, expires_raw = row
                    expires_at = datetime.fromisoformat(expires_raw)
                    if expires_at.tzinfo is None:
                        expires_at = expires_at.replace(tzinfo=timezone.utc)
                    if now >= expires_at:
                        conn.execute(
                            "DELETE FROM sessions WHERE session_id = ?",
                            (session_id,),
                        )
                        conn.commit()
                        raise SessionExpiredError("Session has expired.")
            except SessionStoreError:
                raise
            except Exception as exc:
                raise SessionStoreUnavailableError(
                    f"Failed to load session from SQLite: {type(exc).__name__}"
                ) from exc

        return DiagnosticSession.model_validate_json(payload)

    def update(
        self, session: DiagnosticSession, expected_version: int
    ) -> DiagnosticSession:
        now = datetime.now(timezone.utc)
        with self._lock:
            try:
                with self._connect() as conn:
                    row = conn.execute(
                        "SELECT version, expires_at FROM sessions WHERE session_id = ?",
                        (session.session_id,),
                    ).fetchone()
                    if row is None:
                        raise SessionNotFoundError("Session not found.")
                    current_version, expires_raw = row
                    expires_at = datetime.fromisoformat(expires_raw)
                    if expires_at.tzinfo is None:
                        expires_at = expires_at.replace(tzinfo=timezone.utc)
                    if now >= expires_at:
                        conn.execute(
                            "DELETE FROM sessions WHERE session_id = ?",
                            (session.session_id,),
                        )
                        conn.commit()
                        raise SessionExpiredError("Session has expired.")
                    if current_version != expected_version:
                        raise SessionConflictError(
                            f"Concurrent session update conflict (expected version {expected_version}, "
                            f"found {current_version})."
                        )

                    new_version = expected_version + 1
                    updated = session.model_copy(
                        update={"version": new_version, "updated_at": now}
                    )
                    new_payload = updated.model_dump_json()
                    new_expires = (now + timedelta(seconds=self._ttl_seconds)).isoformat()
                    conn.execute(
                        "UPDATE sessions SET version = ?, payload = ?, expires_at = ? WHERE session_id = ?",
                        (new_version, new_payload, new_expires, session.session_id),
                    )
                    conn.commit()
            except SessionStoreError:
                raise
            except Exception as exc:
                raise SessionStoreUnavailableError(
                    f"Failed to update session in SQLite: {type(exc).__name__}"
                ) from exc

        return DiagnosticSession.model_validate_json(new_payload)


class PostgresSessionStore:
    """PostgreSQL-backed persistent session store using psycopg 3."""

    def __init__(
        self,
        database_url: Optional[str],
        ttl_seconds: int = 86400,
        max_doc_bytes: int = 900_000,
        *,
        connect_timeout: int = 15,
        db: Optional[PostgresDatabase] = None,
    ) -> None:
        self._ttl_seconds = max(1, ttl_seconds)
        self._max_doc_bytes = max_doc_bytes
        self._db = db or PostgresDatabase(database_url, connect_timeout=connect_timeout)
        try:
            with self._db.transaction() as conn:
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS circuit_doc_sessions (
                        session_id TEXT PRIMARY KEY,
                        version INTEGER NOT NULL,
                        payload JSONB NOT NULL,
                        created_at TIMESTAMPTZ NOT NULL,
                        updated_at TIMESTAMPTZ NOT NULL,
                        expires_at TIMESTAMPTZ NOT NULL
                    )
                    """
                )
                conn.execute(
                    """
                    CREATE INDEX IF NOT EXISTS idx_circuit_doc_sessions_expires_at
                    ON circuit_doc_sessions (expires_at)
                    """
                )
        except PostgresConfigurationError:
            raise
        except Exception as exc:
            raise SessionStoreUnavailableError(
                f"PostgreSQL session store is unavailable: {type(exc).__name__}"
            ) from exc

    @staticmethod
    def _normalize_dt(value: Any) -> datetime:
        if isinstance(value, datetime):
            return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)
        if isinstance(value, str):
            parsed = datetime.fromisoformat(value)
            return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=timezone.utc)
        raise SessionStoreError("Invalid timestamp stored in PostgreSQL session record.")

    def _serialize(self, session: DiagnosticSession) -> str:
        payload_json = session.model_dump_json()
        encoded_size = len(payload_json.encode("utf-8"))
        if encoded_size > self._max_doc_bytes:
            raise SessionStoreError(
                f"Session document exceeds maximum allowed size ({encoded_size} > {self._max_doc_bytes} bytes)."
            )
        return payload_json

    @staticmethod
    def _deserialize(payload: Any) -> DiagnosticSession:
        try:
            if isinstance(payload, (str, bytes, bytearray)):
                return DiagnosticSession.model_validate_json(payload)
            return DiagnosticSession.model_validate(payload)
        except ValidationError as exc:
            raise SessionStoreError(f"Corrupted session data in PostgreSQL: {exc}") from exc

    def create(self, session: DiagnosticSession) -> DiagnosticSession:
        now = datetime.now(timezone.utc)
        stored = session.model_copy(
            update={"created_at": now, "updated_at": now, "version": 1}
        )
        expires_at = now + timedelta(seconds=self._ttl_seconds)
        payload_json = self._serialize(stored)

        try:
            with self._db.transaction() as conn:
                conn.execute(
                    """
                    DELETE FROM circuit_doc_sessions
                    WHERE session_id IN (
                        SELECT session_id
                        FROM circuit_doc_sessions
                        WHERE expires_at <= %s
                        LIMIT 100
                    )
                    """,
                    (now,),
                )
                row = conn.execute(
                    """
                    INSERT INTO circuit_doc_sessions (
                        session_id, version, payload, created_at, updated_at, expires_at
                    )
                    VALUES (%s, %s, %s::jsonb, %s, %s, %s)
                    ON CONFLICT (session_id) DO NOTHING
                    RETURNING session_id
                    """,
                    (stored.session_id, 1, payload_json, now, now, expires_at),
                ).fetchone()
                if row is None:
                    raise SessionConflictError(
                        f"Session '{stored.session_id}' already exists."
                    )
        except SessionStoreError:
            raise
        except Exception as exc:
            raise SessionStoreUnavailableError(
                f"Failed to create session in PostgreSQL: {type(exc).__name__}"
            ) from exc

        return DiagnosticSession.model_validate_json(payload_json)

    def get(self, session_id: str) -> DiagnosticSession:
        now = datetime.now(timezone.utc)
        expired = False
        payload: Any = None
        try:
            with self._db.transaction() as conn:
                row = conn.execute(
                    """
                    SELECT payload, expires_at
                    FROM circuit_doc_sessions
                    WHERE session_id = %s
                    """,
                    (session_id,),
                ).fetchone()
                if row is None:
                    raise SessionNotFoundError("Session not found.")
                payload, expires_raw = row
                expires_at = self._normalize_dt(expires_raw)
                if now >= expires_at:
                    conn.execute(
                        "DELETE FROM circuit_doc_sessions WHERE session_id = %s",
                        (session_id,),
                    )
                    expired = True
        except SessionStoreError:
            raise
        except Exception as exc:
            raise SessionStoreUnavailableError(
                f"Failed to load session from PostgreSQL: {type(exc).__name__}"
            ) from exc

        if expired:
            raise SessionExpiredError("Session has expired.")
        return self._deserialize(payload)

    def update(
        self, session: DiagnosticSession, expected_version: int
    ) -> DiagnosticSession:
        now = datetime.now(timezone.utc)
        new_version = expected_version + 1
        updated = session.model_copy(
            update={"version": new_version, "updated_at": now}
        )
        new_payload_json = self._serialize(updated)
        new_expires = now + timedelta(seconds=self._ttl_seconds)
        expired = False

        try:
            with self._db.transaction() as conn:
                conn.execute(
                    """
                    DELETE FROM circuit_doc_sessions
                    WHERE session_id IN (
                        SELECT session_id
                        FROM circuit_doc_sessions
                        WHERE expires_at <= %s
                        LIMIT 100
                    )
                    """,
                    (now,),
                )
                row = conn.execute(
                    """
                    SELECT version, expires_at
                    FROM circuit_doc_sessions
                    WHERE session_id = %s
                    FOR UPDATE
                    """,
                    (session.session_id,),
                ).fetchone()
                if row is None:
                    raise SessionNotFoundError("Session not found.")
                current_version, expires_raw = row
                expires_at = self._normalize_dt(expires_raw)
                if now >= expires_at:
                    conn.execute(
                        "DELETE FROM circuit_doc_sessions WHERE session_id = %s",
                        (session.session_id,),
                    )
                    expired = True
                else:
                    if int(current_version) != expected_version:
                        raise SessionConflictError(
                            f"Concurrent session update conflict (expected version {expected_version}, "
                            f"found {current_version})."
                        )
                    conn.execute(
                        """
                        UPDATE circuit_doc_sessions
                        SET version = %s, payload = %s::jsonb, updated_at = %s, expires_at = %s
                        WHERE session_id = %s
                        """,
                        (new_version, new_payload_json, now, new_expires, session.session_id),
                    )
        except SessionStoreError:
            raise
        except Exception as exc:
            raise SessionStoreUnavailableError(
                f"Failed to update session in PostgreSQL: {type(exc).__name__}"
            ) from exc

        if expired:
            raise SessionExpiredError("Session has expired.")
        return DiagnosticSession.model_validate_json(new_payload_json)


def create_session_store(settings: Settings) -> SessionStore:
    """Create the configured session store without silently falling back on DB errors."""
    if settings.session_store == "memory":
        return InMemorySessionStore(ttl_seconds=settings.session_ttl_seconds)
    if settings.session_store == "sqlite":
        return SqliteSessionStore(
            db_path=settings.sqlite_db_path,
            ttl_seconds=settings.session_ttl_seconds,
        )
    if settings.session_store == "firestore":
        return FirestoreSessionStore(
            collection_name=settings.firestore_collection,
            ttl_seconds=settings.session_ttl_seconds,
            max_doc_bytes=settings.max_session_doc_bytes,
        )
    if settings.session_store == "postgres":
        return PostgresSessionStore(
            database_url=settings.database_url,
            ttl_seconds=settings.session_ttl_seconds,
            max_doc_bytes=settings.max_session_doc_bytes,
            connect_timeout=settings.database_connect_timeout_seconds,
        )
    raise ValueError(
        f"Unsupported SESSION_STORE '{settings.session_store}'. "
        "Expected 'memory', 'sqlite', 'firestore', or 'postgres'."
    )
