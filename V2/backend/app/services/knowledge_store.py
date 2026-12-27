import contextlib
import hashlib
import json
import math
import sqlite3
import threading
import time
from collections.abc import Iterator
from contextvars import ContextVar
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional, Protocol

from app.core.config import Settings
from app.models.knowledge import (
    Citation,
    DocumentMetadata,
    KnowledgeChunk,
    KnowledgeSourceType,
    RetrievedChunk,
)
from app.services.postgres import PostgresDatabase

try:
    import psycopg as _psycopg

    _PG_ERRORS: tuple[type[BaseException], ...] = (_psycopg.Error,)
except Exception:  # pragma: no cover - optional when psycopg is not installed
    _PG_ERRORS = ()


class KnowledgeStoreError(RuntimeError):
    """Base error for knowledge store operations."""


class KnowledgeDimensionError(KnowledgeStoreError):
    """Raised when an embedding vector does not match the configured dimension."""


class KnowledgeLockTimeoutError(KnowledgeStoreError):
    """Raised when acquiring the knowledge initialization lock times out."""


def _advisory_lock_key(lock_name: str) -> int:
    """Derive a deterministic positive signed 64-bit PostgreSQL advisory lock key."""
    digest = hashlib.sha256(f"circuit_doc:{lock_name}".encode("utf-8")).digest()
    return int.from_bytes(digest[:8], "big") & 0x7FFF_FFFF_FFFF_FFFF


def format_citation(
    *,
    metadata: DocumentMetadata,
    page_number: Optional[int],
    section: Optional[str],
) -> Citation:
    """Build an honest citation distinguishing PDF pages from structured Python references."""
    doc_id_part = metadata.document_number or metadata.title
    rev_part = f" ({metadata.revision})" if metadata.revision else ""
    if metadata.source_type == KnowledgeSourceType.PDF:
        page_part = f", p. {page_number}" if page_number is not None else ""
        sec_part = f" — {section}" if section else ""
        mfg_part = f"{metadata.manufacturer} " if metadata.manufacturer else ""
        label = f"[pdf] {mfg_part}{doc_id_part}{rev_part}{page_part}{sec_part}"
    else:
        sec_part = f" — {section}" if section else ""
        label = f"[structured_reference] {metadata.title} ({doc_id_part}{rev_part}){sec_part}"

    return Citation(
        source_type=metadata.source_type,
        doc_id=metadata.doc_id,
        title=metadata.title,
        manufacturer=metadata.manufacturer,
        document_number=metadata.document_number,
        revision=metadata.revision,
        page_number=page_number if metadata.source_type == KnowledgeSourceType.PDF else None,
        section=section,
        label=label,
    )


def _cosine_similarity(a: list[float], b: list[float]) -> Optional[float]:
    if len(a) != len(b) or not a:
        return None
    dot = 0.0
    norm_a = 0.0
    norm_b = 0.0
    for x, y in zip(a, b):
        if not (math.isfinite(x) and math.isfinite(y)):
            return None
        dot += x * y
        norm_a += x * x
        norm_b += y * y
    denom = math.sqrt(norm_a) * math.sqrt(norm_b)
    if denom <= 0.0:
        return None
    return dot / denom


class KnowledgeStore(Protocol):
    """Abstract knowledge persistence and vector retrieval interface."""

    def upsert_chunks(self, chunks: list[KnowledgeChunk]) -> int: ...

    def search(
        self,
        query_embedding: list[float],
        *,
        top_k: int = 4,
        component_family: Optional[str] = None,
    ) -> list[RetrievedChunk]: ...

    def get_cached_embedding(self, cache_key: str) -> Optional[list[float]]: ...

    def set_cached_embedding(
        self, cache_key: str, model_id: str, embedding: list[float]
    ) -> None: ...

    def count_chunks(self) -> int: ...

    def get_existing_chunk_ids(self, chunk_ids: list[str]) -> set[str]: ...

    @contextlib.contextmanager
    def initialization_lock(
        self,
        lock_name: str,
        *,
        timeout_seconds: float = 10.0,
        poll_interval_seconds: float = 0.2,
        sleep_fn: Optional[Any] = None,
    ) -> Iterator[None]: ...


class SqliteKnowledgeStore:
    """Local SQLite-backed knowledge chunk and embedding cache store."""

    def __init__(self, db_path: str, expected_dimensions: int = 3072) -> None:
        self._db_path = db_path
        self._expected_dimensions = max(1, int(expected_dimensions))
        self._lock = threading.Lock()
        self._init_lock = threading.Lock()
        try:
            Path(self._db_path).parent.mkdir(parents=True, exist_ok=True)
            with self._connect() as conn:
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS knowledge_chunks (
                        chunk_id TEXT PRIMARY KEY,
                        doc_id TEXT NOT NULL,
                        source_type TEXT NOT NULL,
                        component_family TEXT,
                        page_number INTEGER,
                        section TEXT,
                        chunk_index INTEGER NOT NULL,
                        content TEXT NOT NULL,
                        metadata_json TEXT NOT NULL,
                        embedding_json TEXT NOT NULL,
                        embedding_dim INTEGER NOT NULL,
                        updated_at TEXT NOT NULL
                    )
                    """
                )
                conn.execute(
                    """
                    CREATE INDEX IF NOT EXISTS idx_knowledge_chunks_family
                    ON knowledge_chunks (component_family)
                    """
                )
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS embedding_cache (
                        cache_key TEXT PRIMARY KEY,
                        model_id TEXT NOT NULL,
                        embedding_json TEXT NOT NULL,
                        embedding_dim INTEGER NOT NULL,
                        updated_at TEXT NOT NULL
                    )
                    """
                )
                conn.commit()
        except KnowledgeStoreError:
            raise
        except Exception as exc:
            raise KnowledgeStoreError(
                f"Failed to initialize SQLite knowledge store: {type(exc).__name__}"
            ) from exc

    @contextlib.contextmanager
    def _connect(self):
        conn = sqlite3.connect(self._db_path, timeout=10.0)
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            yield conn
        finally:
            conn.close()

    def _validate_embedding(self, embedding: list[float]) -> list[float]:
        if len(embedding) != self._expected_dimensions:
            raise KnowledgeDimensionError(
                f"Embedding dimension mismatch: expected {self._expected_dimensions}, "
                f"got {len(embedding)}."
            )
        cleaned: list[float] = []
        for val in embedding:
            if not isinstance(val, (int, float)) or isinstance(val, bool) or not math.isfinite(val):
                raise KnowledgeDimensionError("Embedding contains non-finite or non-numeric values.")
            cleaned.append(float(val))
        return cleaned

    def upsert_chunks(self, chunks: list[KnowledgeChunk]) -> int:
        if not chunks:
            return 0
        now = datetime.now(timezone.utc).isoformat()
        rows = []
        for chunk in chunks:
            vec = self._validate_embedding(chunk.embedding)
            page_num = (
                chunk.page_number
                if chunk.source_type == KnowledgeSourceType.PDF
                else None
            )
            rows.append(
                (
                    chunk.chunk_id,
                    chunk.doc_id,
                    chunk.source_type.value,
                    (chunk.metadata.component_family or "").strip().upper() or None,
                    page_num,
                    chunk.section,
                    chunk.chunk_index,
                    chunk.content,
                    chunk.metadata.model_dump_json(),
                    json.dumps(vec),
                    len(vec),
                    now,
                )
            )

        with self._lock:
            with self._connect() as conn:
                conn.executemany(
                    """
                    INSERT OR REPLACE INTO knowledge_chunks (
                        chunk_id, doc_id, source_type, component_family,
                        page_number, section, chunk_index, content,
                        metadata_json, embedding_json, embedding_dim, updated_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    rows,
                )
                conn.commit()
        return len(rows)

    def search(
        self,
        query_embedding: list[float],
        *,
        top_k: int = 4,
        component_family: Optional[str] = None,
    ) -> list[RetrievedChunk]:
        query_vec = self._validate_embedding(query_embedding)
        limit = max(1, int(top_k))
        family_filter = (component_family or "").strip().upper() or None

        with self._lock:
            with self._connect() as conn:
                if family_filter:
                    cursor = conn.execute(
                        """
                        SELECT chunk_id, page_number, section, content, metadata_json, embedding_json
                        FROM knowledge_chunks
                        WHERE component_family = ?
                        """,
                        (family_filter,),
                    )
                else:
                    cursor = conn.execute(
                        """
                        SELECT chunk_id, page_number, section, content, metadata_json, embedding_json
                        FROM knowledge_chunks
                        """
                    )
                rows = cursor.fetchall()

        scored: list[RetrievedChunk] = []
        for chunk_id, page_number, section, content, metadata_json, embedding_json in rows:
            try:
                raw_vec = json.loads(embedding_json)
                if not isinstance(raw_vec, list):
                    continue
                vec = [float(x) for x in raw_vec]
                sim = _cosine_similarity(query_vec, vec)
                if sim is None:
                    continue
                metadata = DocumentMetadata.model_validate_json(metadata_json)
            except Exception:
                # Safely ignore corrupted/malformed stored rows instead of crashing retrieval
                continue

            citation = format_citation(
                metadata=metadata,
                page_number=page_number,
                section=section,
            )
            scored.append(
                RetrievedChunk(
                    chunk_id=chunk_id,
                    content=content,
                    score=round(sim, 6),
                    citation=citation,
                )
            )

        scored.sort(key=lambda item: item.score, reverse=True)
        return scored[:limit]

    def get_cached_embedding(self, cache_key: str) -> Optional[list[float]]:
        with self._lock:
            with self._connect() as conn:
                row = conn.execute(
                    "SELECT embedding_json, embedding_dim FROM embedding_cache WHERE cache_key = ?",
                    (cache_key,),
                ).fetchone()
        if row is None:
            return None
        raw_json, dim = row
        if int(dim) != self._expected_dimensions:
            return None
        try:
            parsed = json.loads(raw_json)
            if not isinstance(parsed, list) or len(parsed) != self._expected_dimensions:
                return None
            return [float(x) for x in parsed]
        except Exception:
            return None

    def set_cached_embedding(
        self, cache_key: str, model_id: str, embedding: list[float]
    ) -> None:
        vec = self._validate_embedding(embedding)
        now = datetime.now(timezone.utc).isoformat()
        with self._lock:
            with self._connect() as conn:
                conn.execute(
                    """
                    INSERT OR REPLACE INTO embedding_cache (
                        cache_key, model_id, embedding_json, embedding_dim, updated_at
                    )
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (cache_key, model_id, json.dumps(vec), len(vec), now),
                )
                conn.commit()

    def count_chunks(self) -> int:
        with self._lock:
            with self._connect() as conn:
                row = conn.execute("SELECT COUNT(*) FROM knowledge_chunks").fetchone()
        return int(row[0]) if row is not None else 0

    def get_existing_chunk_ids(self, chunk_ids: list[str]) -> set[str]:
        clean_ids = [cid for cid in chunk_ids if cid]
        if not clean_ids:
            return set()
        placeholders = ", ".join("?" for _ in clean_ids)
        with self._lock:
            with self._connect() as conn:
                rows = conn.execute(
                    f"SELECT chunk_id FROM knowledge_chunks WHERE chunk_id IN ({placeholders})",
                    tuple(clean_ids),
                ).fetchall()
        return {str(row[0]) for row in rows}

    @contextlib.contextmanager
    def initialization_lock(
        self,
        lock_name: str,
        *,
        timeout_seconds: float = 10.0,
        poll_interval_seconds: float = 0.2,
        sleep_fn: Optional[Any] = None,
    ) -> Iterator[None]:
        acquired = self._init_lock.acquire(timeout=max(0.0, float(timeout_seconds)))
        if not acquired:
            raise KnowledgeLockTimeoutError(
                f"Timed out waiting for SQLite knowledge initialization lock '{lock_name}'."
            )
        try:
            yield
        finally:
            self._init_lock.release()


def _validate_embedding_vector(
    embedding: list[float], expected_dimensions: int
) -> list[float]:
    if len(embedding) != expected_dimensions:
        raise KnowledgeDimensionError(
            f"Embedding dimension mismatch: expected {expected_dimensions}, "
            f"got {len(embedding)}."
        )
    cleaned: list[float] = []
    for val in embedding:
        if not isinstance(val, (int, float)) or isinstance(val, bool) or not math.isfinite(val):
            raise KnowledgeDimensionError("Embedding contains non-finite or non-numeric values.")
        cleaned.append(float(val))
    return cleaned


class PostgresKnowledgeStore:
    """Neon/PostgreSQL-backed knowledge chunk and embedding cache store using JSONB vectors."""

    def __init__(
        self,
        db: PostgresDatabase,
        *,
        expected_dimensions: int = 3072,
    ) -> None:
        self._db = db
        self._expected_dimensions = max(1, int(expected_dimensions))
        self._tx_conn: ContextVar[Optional[Any]] = ContextVar(
            f"pg_knowledge_tx_conn_{id(self)}", default=None
        )
        self._ensure_schema()

    @contextlib.contextmanager
    def _read_conn(self) -> Iterator[Any]:
        active = self._tx_conn.get()
        if active is not None:
            yield active
            return
        with self._db.connection() as conn:
            yield conn

    @contextlib.contextmanager
    def _write_conn(self) -> Iterator[Any]:
        active = self._tx_conn.get()
        if active is not None:
            yield active
            return
        with self._db.transaction() as conn:
            yield conn

    def _ensure_schema(self) -> None:
        try:
            with self._db.transaction() as conn:
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS circuit_doc_knowledge (
                        chunk_id TEXT PRIMARY KEY,
                        doc_id TEXT NOT NULL,
                        source_type TEXT NOT NULL,
                        component_family TEXT,
                        page_number INTEGER,
                        section TEXT,
                        chunk_index INTEGER NOT NULL,
                        content TEXT NOT NULL,
                        metadata_json JSONB NOT NULL,
                        embedding_json JSONB NOT NULL,
                        embedding_dim INTEGER NOT NULL,
                        updated_at TIMESTAMPTZ NOT NULL
                    )
                    """
                )
                conn.execute(
                    """
                    CREATE INDEX IF NOT EXISTS idx_circuit_doc_knowledge_family
                    ON circuit_doc_knowledge (component_family)
                    """
                )
                conn.execute(
                    """
                    CREATE INDEX IF NOT EXISTS idx_circuit_doc_knowledge_doc_id
                    ON circuit_doc_knowledge (doc_id)
                    """
                )
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS circuit_doc_embedding_cache (
                        cache_key TEXT PRIMARY KEY,
                        model_id TEXT NOT NULL,
                        embedding_json JSONB NOT NULL,
                        embedding_dim INTEGER NOT NULL,
                        updated_at TIMESTAMPTZ NOT NULL
                    )
                    """
                )
        except KnowledgeStoreError:
            raise
        except Exception as exc:
            raise KnowledgeStoreError(
                f"Failed to initialize PostgreSQL knowledge store: {type(exc).__name__}"
            ) from exc

    def upsert_chunks(self, chunks: list[KnowledgeChunk]) -> int:
        if not chunks:
            return 0
        now = datetime.now(timezone.utc)
        rows = []
        for chunk in chunks:
            vec = _validate_embedding_vector(chunk.embedding, self._expected_dimensions)
            page_num = (
                chunk.page_number
                if chunk.source_type == KnowledgeSourceType.PDF
                else None
            )
            rows.append(
                (
                    chunk.chunk_id,
                    chunk.doc_id,
                    chunk.source_type.value,
                    (chunk.metadata.component_family or "").strip().upper() or None,
                    page_num,
                    chunk.section,
                    chunk.chunk_index,
                    chunk.content,
                    chunk.metadata.model_dump_json(),
                    json.dumps(vec),
                    len(vec),
                    now,
                )
            )

        sql = """
            INSERT INTO circuit_doc_knowledge (
                chunk_id, doc_id, source_type, component_family,
                page_number, section, chunk_index, content,
                metadata_json, embedding_json, embedding_dim, updated_at
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s::jsonb, %s, %s)
            ON CONFLICT (chunk_id) DO UPDATE SET
                doc_id = EXCLUDED.doc_id,
                source_type = EXCLUDED.source_type,
                component_family = EXCLUDED.component_family,
                page_number = EXCLUDED.page_number,
                section = EXCLUDED.section,
                chunk_index = EXCLUDED.chunk_index,
                content = EXCLUDED.content,
                metadata_json = EXCLUDED.metadata_json,
                embedding_json = EXCLUDED.embedding_json,
                embedding_dim = EXCLUDED.embedding_dim,
                updated_at = EXCLUDED.updated_at
        """
        try:
            with self._write_conn() as conn:
                for row in rows:
                    conn.execute(sql, row)
        except (KnowledgeStoreError, KnowledgeDimensionError):
            raise
        except _PG_ERRORS as exc:
            raise KnowledgeStoreError(
                f"PostgreSQL knowledge store write failed: {type(exc).__name__}"
            ) from exc
        return len(rows)

    def search(
        self,
        query_embedding: list[float],
        *,
        top_k: int = 4,
        component_family: Optional[str] = None,
    ) -> list[RetrievedChunk]:
        query_vec = _validate_embedding_vector(query_embedding, self._expected_dimensions)
        limit = max(1, int(top_k))
        family_filter = (component_family or "").strip().upper() or None

        with self._read_conn() as conn:
            if family_filter:
                rows = conn.execute(
                    """
                    SELECT chunk_id, page_number, section, content, metadata_json, embedding_json
                    FROM circuit_doc_knowledge
                    WHERE component_family = %s
                    """,
                    (family_filter,),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT chunk_id, page_number, section, content, metadata_json, embedding_json
                    FROM circuit_doc_knowledge
                    """
                ).fetchall()

        scored: list[RetrievedChunk] = []
        for chunk_id, page_number, section, content, raw_metadata, raw_embedding in rows:
            try:
                raw_vec = (
                    json.loads(raw_embedding)
                    if isinstance(raw_embedding, str)
                    else raw_embedding
                )
                if not isinstance(raw_vec, list):
                    continue
                vec = [float(x) for x in raw_vec]
                sim = _cosine_similarity(query_vec, vec)
                if sim is None:
                    continue
                metadata = (
                    DocumentMetadata.model_validate_json(raw_metadata)
                    if isinstance(raw_metadata, str)
                    else DocumentMetadata.model_validate(raw_metadata)
                )
            except Exception:
                continue

            citation = format_citation(
                metadata=metadata,
                page_number=page_number,
                section=section,
            )
            scored.append(
                RetrievedChunk(
                    chunk_id=chunk_id,
                    content=content,
                    score=round(sim, 6),
                    citation=citation,
                )
            )

        scored.sort(key=lambda item: item.score, reverse=True)
        return scored[:limit]

    def get_cached_embedding(self, cache_key: str) -> Optional[list[float]]:
        with self._read_conn() as conn:
            row = conn.execute(
                """
                SELECT embedding_json, embedding_dim
                FROM circuit_doc_embedding_cache
                WHERE cache_key = %s
                """,
                (cache_key,),
            ).fetchone()
        if row is None:
            return None
        raw_embedding, dim = row
        if int(dim) != self._expected_dimensions:
            return None
        try:
            parsed = (
                json.loads(raw_embedding)
                if isinstance(raw_embedding, str)
                else raw_embedding
            )
            if not isinstance(parsed, list) or len(parsed) != self._expected_dimensions:
                return None
            return [float(x) for x in parsed]
        except Exception:
            return None

    def set_cached_embedding(
        self, cache_key: str, model_id: str, embedding: list[float]
    ) -> None:
        vec = _validate_embedding_vector(embedding, self._expected_dimensions)
        now = datetime.now(timezone.utc)
        try:
            with self._write_conn() as conn:
                conn.execute(
                    """
                    INSERT INTO circuit_doc_embedding_cache (
                        cache_key, model_id, embedding_json, embedding_dim, updated_at
                    )
                    VALUES (%s, %s, %s::jsonb, %s, %s)
                    ON CONFLICT (cache_key) DO UPDATE SET
                        model_id = EXCLUDED.model_id,
                        embedding_json = EXCLUDED.embedding_json,
                        embedding_dim = EXCLUDED.embedding_dim,
                        updated_at = EXCLUDED.updated_at
                    """,
                    (cache_key, model_id, json.dumps(vec), len(vec), now),
                )
        except (KnowledgeStoreError, KnowledgeDimensionError):
            raise
        except _PG_ERRORS as exc:
            raise KnowledgeStoreError(
                f"PostgreSQL embedding cache write failed: {type(exc).__name__}"
            ) from exc

    def count_chunks(self) -> int:
        with self._read_conn() as conn:
            row = conn.execute("SELECT COUNT(*) FROM circuit_doc_knowledge").fetchone()
        return int(row[0]) if row is not None else 0

    def get_existing_chunk_ids(self, chunk_ids: list[str]) -> set[str]:
        clean_ids = [cid for cid in chunk_ids if cid]
        if not clean_ids:
            return set()
        with self._read_conn() as conn:
            rows = conn.execute(
                "SELECT chunk_id FROM circuit_doc_knowledge WHERE chunk_id = ANY(%s)",
                (clean_ids,),
            ).fetchall()
        return {str(row[0]) for row in rows}

    @contextlib.contextmanager
    def initialization_lock(
        self,
        lock_name: str,
        *,
        timeout_seconds: float = 10.0,
        poll_interval_seconds: float = 0.2,
        sleep_fn: Optional[Any] = None,
    ) -> Iterator[None]:
        """Acquire a PgBouncer-safe transaction-scoped PostgreSQL advisory lock."""
        lock_key = _advisory_lock_key(lock_name)
        wait_fn = sleep_fn or time.sleep
        deadline = time.monotonic() + max(0.0, float(timeout_seconds))
        interval = max(0.01, float(poll_interval_seconds))

        with self._db.transaction() as conn:
            while True:
                row = conn.execute(
                    "SELECT pg_try_advisory_xact_lock(%s)",
                    (lock_key,),
                ).fetchone()
                if row is not None and bool(row[0]):
                    break
                if time.monotonic() >= deadline:
                    raise KnowledgeLockTimeoutError(
                        f"Timed out waiting for PostgreSQL advisory lock '{lock_name}'."
                    )
                wait_fn(interval)

            token = self._tx_conn.set(conn)
            try:
                yield
            finally:
                self._tx_conn.reset(token)


def create_knowledge_store(
    settings: Settings, *, store: Optional[Any] = None
) -> KnowledgeStore:
    """Create the configured KnowledgeStore (PostgreSQL in Neon mode, SQLite locally)."""
    if settings.session_store == "postgres":
        existing_db = getattr(store, "_db", None)
        db = existing_db or PostgresDatabase(
            settings.database_url,
            connect_timeout=settings.database_connect_timeout_seconds,
        )
        return PostgresKnowledgeStore(
            db,
            expected_dimensions=settings.gemini_embedding_dimensions,
        )
    return SqliteKnowledgeStore(
        db_path=settings.rag_knowledge_db_path,
        expected_dimensions=settings.gemini_embedding_dimensions,
    )
