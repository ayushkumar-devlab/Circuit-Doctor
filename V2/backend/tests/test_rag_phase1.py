import contextlib
import json
import math
import sqlite3
import tempfile
import unittest
from pathlib import Path

from app.core.config import Settings
from app.models.knowledge import (
    DocumentMetadata,
    KnowledgeChunk,
    KnowledgeSourceType,
)
from app.services.ai_usage import (
    AIQuotaExceededError,
    AIUsageStoreUnavailableError,
    AIUsageTracker,
    scoped_usage_user,
)
from app.services.knowledge_store import (
    KnowledgeDimensionError,
    SqliteKnowledgeStore,
)
from app.services.rag_service import (
    EmbeddingUnavailableError,
    KnowledgeDocumentNotFoundError,
    RAGService,
    chunk_text_with_headings,
)


def _topic_embedding(text: str, _model: str = "gemini-embedding-001", dims: int = 8) -> list[float]:
    """Deterministic unit-normalized topic embedding for offline unit tests."""
    lower = text.lower()
    vec = [0.05] * dims
    if "pin 4" in lower or "reset" in lower:
        vec[0] += 1.0
    if "frequency" in lower or "0.693" in lower or "1.44" in lower or "formula" in lower:
        vec[1] += 2.0
    if "pin 8" in lower or "vcc" in lower or "supply" in lower:
        vec[2] += 1.0
    if "pin 5" in lower or "cont" in lower or "10 nf" in lower:
        vec[3] += 1.0
    if "thermal" in lower or "package" in lower:
        vec[4] += 1.0
    norm = math.sqrt(sum(x * x for x in vec))
    return [x / norm for x in vec]


def _build_two_page_pdf(path: Path) -> None:
    """Create a minimal valid 2-page PDF with extractable text using standard PDF objects."""
    def _stream_obj(text_lines: list[str]) -> bytes:
        ops = ["BT", "/F1 12 Tf", "72 720 Td"]
        for i, line in enumerate(text_lines):
            escaped = line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
            if i > 0:
                ops.append("0 -18 Td")
            ops.append(f"({escaped}) Tj")
        ops.append("ET")
        body = "\n".join(ops).encode("latin-1")
        return b"<< /Length " + str(len(body)).encode("ascii") + b" >>\nstream\n" + body + b"\nendstream"

    objects: list[bytes] = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R 4 0 R] /Count 2 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 5 0 R >> >> /Contents 6 0 R >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 5 0 R >> >> /Contents 7 0 R >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        _stream_obj([
            "Section 4: Pin Configuration and Functions",
            "Pin 4 RESET is active low and must be tied to VCC in astable mode.",
        ]),
        _stream_obj([
            "Section 6.3.2: Astable Operation",
            "Astable frequency is f = 1.44 / ((R1 + 2 * R2) * C1).",
        ]),
    ]

    pdf = bytearray(b"%PDF-1.4\n")
    offsets: list[int] = [0]
    for idx, obj in enumerate(objects, start=1):
        offsets.append(len(pdf))
        pdf.extend(f"{idx} 0 obj\n".encode("ascii"))
        pdf.extend(obj)
        pdf.extend(b"\nendobj\n")

    xref_pos = len(pdf)
    pdf.extend(f"xref\n0 {len(objects) + 1}\n".encode("ascii"))
    pdf.extend(b"0000000000 65535 f \n")
    for off in offsets[1:]:
        pdf.extend(f"{off:010d} 00000 n \n".encode("ascii"))
    pdf.extend(
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode("ascii")
    )
    path.write_bytes(bytes(pdf))


class TestRAGPhase1(unittest.TestCase):
    def _make_service(self, tmpdir: str, *, dims: int = 8, embed_fn=None) -> tuple[RAGService, SqliteKnowledgeStore]:
        db_path = str(Path(tmpdir) / "knowledge.db")
        cfg = Settings(
            gemini_api_key=None,
            gemini_embedding_model="gemini-embedding-001",
            gemini_embedding_dimensions=dims,
            rag_knowledge_db_path=db_path,
        )
        store = SqliteKnowledgeStore(db_path=db_path, expected_dimensions=dims)
        svc = RAGService(
            settings=cfg,
            store=store,
            embed_fn=embed_fn or (lambda text, model, d: _topic_embedding(text, model, d)),
        )
        return svc, store

    def test_ne555_pin4_reset_and_frequency_retrieval_with_structured_citations(self):
        with tempfile.TemporaryDirectory() as tmp:
            svc, store = self._make_service(tmp)
            count = svc.ingest_ne555_reference_pack()
            self.assertGreaterEqual(count, 10)
            self.assertEqual(store.count_chunks(), count)

            pin4_hits = svc.retrieve(
                "NE555 pin 4 reset voltage in astable mode",
                top_k=3,
                component_family="NE555",
            )
            self.assertGreaterEqual(len(pin4_hits), 1)
            self.assertIn("Pin 4", pin4_hits[0].content)
            self.assertIn("RESET", pin4_hits[0].content)
            self.assertEqual(pin4_hits[0].citation.source_type, KnowledgeSourceType.STRUCTURED_REFERENCE)
            self.assertIsNone(pin4_hits[0].citation.page_number)
            self.assertTrue(pin4_hits[0].citation.label.startswith("[structured_reference]"))
            self.assertEqual(pin4_hits[0].citation.document_number, "SLFS022K")

            freq_hits = svc.retrieve(
                "astable frequency formula 1.44",
                top_k=3,
                component_family="NE555",
            )
            self.assertGreaterEqual(len(freq_hits), 1)
            self.assertIn("1.44", freq_hits[0].content)
            self.assertEqual(freq_hits[0].citation.source_type, KnowledgeSourceType.STRUCTURED_REFERENCE)
            self.assertIsNone(freq_hits[0].citation.page_number)

    def test_pdf_extraction_page_metadata_and_citations(self):
        with tempfile.TemporaryDirectory() as tmp:
            pdf_path = Path(tmp) / "ne555_excerpt.pdf"
            _build_two_page_pdf(pdf_path)

            svc, _ = self._make_service(tmp)
            meta = DocumentMetadata(
                doc_id="ti_slfs022k_pdf",
                title="xx555 Precision Timers",
                manufacturer="Texas Instruments",
                document_number="SLFS022K",
                revision="Rev. K",
                component_family="NE555",
                source_type=KnowledgeSourceType.PDF,
                source_path=str(pdf_path),
            )
            inserted = svc.ingest_pdf(pdf_path, meta)
            self.assertEqual(inserted, 2)

            p1 = svc.retrieve("Pin 4 RESET voltage", top_k=2, component_family="NE555")
            self.assertEqual(p1[0].citation.source_type, KnowledgeSourceType.PDF)
            self.assertEqual(p1[0].citation.page_number, 1)
            self.assertIn("p. 1", p1[0].citation.label)
            self.assertIn("Section 4", p1[0].citation.section or "")

            p2 = svc.retrieve("astable frequency formula", top_k=2, component_family="NE555")
            self.assertEqual(p2[0].citation.source_type, KnowledgeSourceType.PDF)
            self.assertEqual(p2[0].citation.page_number, 2)
            self.assertIn("p. 2", p2[0].citation.label)

    def test_chunking_with_headings_and_overlap(self):
        words = " ".join(f"tok{i:03d}" for i in range(120))
        long_text = f"Section 6.3.2: Astable Operation\n{words}"
        chunks = chunk_text_with_headings(long_text, max_chars=250, overlap_chars=40)
        self.assertGreater(len(chunks), 2)
        for heading, content in chunks:
            self.assertEqual(heading, "Section 6.3.2: Astable Operation")
            self.assertLessEqual(len(content), 250)
        # Verify overlap between consecutive chunks
        last_token_first = chunks[0][1].split()[-1]
        self.assertIn(last_token_first, chunks[1][1])

    def test_embedding_cache_hits_avoid_duplicate_calls(self):
        calls = {"count": 0}

        def _counting_embed(text: str, model: str, dims: int) -> list[float]:
            calls["count"] += 1
            return _topic_embedding(text, model, dims)

        with tempfile.TemporaryDirectory() as tmp:
            svc, _ = self._make_service(tmp, embed_fn=_counting_embed)
            v1 = svc.embed_text("NE555 Pin 4 RESET")
            v2 = svc.embed_text("NE555 Pin 4 RESET")
            self.assertEqual(v1, v2)
            self.assertEqual(calls["count"], 1)

    def test_embedding_dimension_validation_and_no_silent_truncation(self):
        with tempfile.TemporaryDirectory() as tmp:
            svc_bad, _ = self._make_service(
                tmp,
                dims=8,
                embed_fn=lambda text, model, dims: [0.1] * 12,
            )
            with self.assertRaises(KnowledgeDimensionError):
                svc_bad.embed_text("wrong dimension vector")

            store = SqliteKnowledgeStore(
                db_path=str(Path(tmp) / "dim.db"),
                expected_dimensions=8,
            )
            with self.assertRaises(KnowledgeDimensionError):
                store.search([0.1] * 4)

    def test_empty_store_and_malformed_embeddings_handled_safely(self):
        with tempfile.TemporaryDirectory() as tmp:
            svc, store = self._make_service(tmp)
            self.assertEqual(svc.retrieve("NE555 pin 4"), [])

            # Insert a malformed embedding row directly into SQLite and ensure search skips it safely
            with contextlib.closing(sqlite3.connect(str(Path(tmp) / "knowledge.db"))) as conn:
                with conn:
                    conn.execute(
                        """
                        INSERT INTO knowledge_chunks (
                            chunk_id, doc_id, source_type, component_family,
                            page_number, section, chunk_index, content,
                            metadata_json, embedding_json, embedding_dim, updated_at
                        )
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            "bad_row",
                            "doc_bad",
                            "pdf",
                            "NE555",
                            1,
                            "Bad",
                            0,
                            "Corrupted",
                            "{}",
                            json.dumps("not-a-list"),
                            8,
                            "2026-12-27T00:00:00Z",
                        ),
                    )
            self.assertEqual(store.search(_topic_embedding("pin 4")), [])

    def test_missing_document_and_embedding_failure_handling(self):
        with tempfile.TemporaryDirectory() as tmp:
            svc, _ = self._make_service(tmp)
            meta = DocumentMetadata(
                doc_id="missing_doc",
                title="Missing",
                source_type=KnowledgeSourceType.PDF,
            )
            with self.assertRaises(KnowledgeDocumentNotFoundError):
                svc.ingest_pdf(Path(tmp) / "does_not_exist.pdf", meta)

            # Unconfigured GEMINI_API_KEY without custom embed_fn fails cleanly
            cfg_no_key = Settings(
                gemini_api_key=None,
                gemini_embedding_dimensions=8,
                rag_knowledge_db_path=str(Path(tmp) / "nokey.db"),
            )
            svc_no_key = RAGService(settings=cfg_no_key)
            with self.assertRaises(EmbeddingUnavailableError):
                svc_no_key.embed_text("NE555 pin 4")

            # Provider exception fails cleanly
            def _failing_embed(text: str, model: str, dims: int) -> list[float]:
                raise RuntimeError("Upstream 503 unavailable")

            svc_fail, _ = self._make_service(tmp, embed_fn=_failing_embed)
            with self.assertRaises(EmbeddingUnavailableError):
                svc_fail.embed_text("NE555 pin 4")

    def test_duplicate_ingestion_is_idempotent_and_cosine_ordering(self):
        with tempfile.TemporaryDirectory() as tmp:
            svc, store = self._make_service(tmp)
            c1 = svc.ingest_ne555_reference_pack()
            c2 = svc.ingest_ne555_reference_pack()
            self.assertEqual(c1, c2)
            self.assertEqual(store.count_chunks(), c1)

            # Verify cosine similarity ordering: exact match ranks first
            meta = DocumentMetadata(
                doc_id="order_doc",
                title="Order Doc",
                component_family="TEST",
                source_type=KnowledgeSourceType.STRUCTURED_REFERENCE,
            )
            v_exact = [1.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0]
            v_partial = [0.6, 0.8, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0]
            v_ortho = [0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 0.0]
            store.upsert_chunks([
                KnowledgeChunk(
                    chunk_id="c_ortho",
                    doc_id="order_doc",
                    content="Orthogonal",
                    source_type=KnowledgeSourceType.STRUCTURED_REFERENCE,
                    metadata=meta,
                    embedding=v_ortho,
                ),
                KnowledgeChunk(
                    chunk_id="c_exact",
                    doc_id="order_doc",
                    content="Exact match",
                    source_type=KnowledgeSourceType.STRUCTURED_REFERENCE,
                    metadata=meta,
                    embedding=v_exact,
                ),
                KnowledgeChunk(
                    chunk_id="c_partial",
                    doc_id="order_doc",
                    content="Partial match",
                    source_type=KnowledgeSourceType.STRUCTURED_REFERENCE,
                    metadata=meta,
                    embedding=v_partial,
                ),
            ])
            results = store.search(v_exact, top_k=3, component_family="TEST")
            self.assertEqual([r.chunk_id for r in results], ["c_exact", "c_partial", "c_ortho"])
            self.assertGreater(results[0].score, results[1].score)
            self.assertGreater(results[1].score, results[2].score)

    def test_embedding_quota_cache_hit_miss_retry_and_tracker_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = str(Path(tmp) / "quota_rag.db")
            cfg = Settings(
                gemini_api_key=None,
                gemini_embedding_dimensions=8,
                max_ai_retries=1,
                max_retry_delay_seconds=2.0,
                rag_knowledge_db_path=db_path,
            )
            store = SqliteKnowledgeStore(db_path=db_path, expected_dimensions=8)
            tracker = AIUsageTracker(max_daily_requests=3, max_user_daily_requests=3)

            calls = {"count": 0}

            class _Err503(Exception):
                status_code = 503

            def _transient_embed(text: str, model: str, dims: int) -> list[float]:
                calls["count"] += 1
                if calls["count"] == 2:
                    raise _Err503("Transient 503")
                return _topic_embedding(text, model, dims)

            svc = RAGService(
                settings=cfg,
                store=store,
                usage_tracker=tracker,
                embed_fn=_transient_embed,
                sleep_fn=lambda _: None,
            )

            with scoped_usage_user("guest_rag_1"):
                # 1. Cache miss reserves 1 quota slot
                v1 = svc.embed_text("NE555 pin 4")
                self.assertEqual(tracker.daily_count, 1)

                # 2. Cache hit makes zero API calls and consumes zero quota
                v2 = svc.embed_text("NE555 pin 4")
                self.assertEqual(v1, v2)
                self.assertEqual(tracker.daily_count, 1)
                self.assertEqual(calls["count"], 1)

                # 3. Transient 503 triggers bounded retry (2 quota reservations) -> exhausts budget (3/3)
                v3 = svc.embed_text("astable frequency")
                self.assertEqual(len(v3), 8)
                self.assertEqual(tracker.daily_count, 3)

                # 4. Next uncached embedding fails with AIQuotaExceededError
                with self.assertRaises(AIQuotaExceededError):
                    svc.embed_text("new uncached query")

            # 5. Tracker failure prevents untracked embedding call
            class _BrokenTracker:
                def reserve_daily_slot(self, user_id=None):
                    raise AIUsageStoreUnavailableError("Usage store down")

                def record_usage(self, **kwargs):
                    pass

            embed_called = {"flag": False}

            def _should_not_run(text, model, dims):
                embed_called["flag"] = True
                return _topic_embedding(text, model, dims)

            svc_broken = RAGService(
                settings=cfg,
                store=SqliteKnowledgeStore(db_path=str(Path(tmp) / "b.db"), expected_dimensions=8),
                usage_tracker=_BrokenTracker(),
                embed_fn=_should_not_run,
            )
            with self.assertRaises(AIUsageStoreUnavailableError):
                svc_broken.embed_text("blocked query")
            self.assertFalse(embed_called["flag"])

    def test_idempotent_init_empty_store_short_circuit_restart_and_concurrency(self):
        import concurrent.futures

        with tempfile.TemporaryDirectory() as tmp:
            db_path = str(Path(tmp) / "rag_init.db")
            cfg = Settings(
                gemini_api_key=None,
                gemini_embedding_dimensions=8,
                rag_knowledge_db_path=db_path,
            )

            # 1. Empty store short-circuits retrieve() with 0 embedding calls
            embed_calls = {"count": 0}

            def _counting_embed(text: str, model: str, dims: int) -> list[float]:
                embed_calls["count"] += 1
                return _topic_embedding(text, model, dims)

            svc = RAGService(settings=cfg, embed_fn=_counting_embed)
            self.assertFalse(svc.get_readiness_status()["ready"])
            self.assertEqual(svc.retrieve("NE555 pin 4"), [])
            self.assertEqual(embed_calls["count"], 0)

            # 2. Missing GEMINI_API_KEY during startup init defers safely
            svc_no_key = RAGService(settings=cfg)
            init_no_key = svc_no_key.ensure_ne555_reference_pack_initialized()
            self.assertFalse(init_no_key["ready"])
            self.assertEqual(init_no_key["reason"], "missing_gemini_api_key")

            # 3. Gemini 503 during startup init defers safely without crashing
            class _Err503(Exception):
                status_code = 503

            tracker = AIUsageTracker(max_daily_requests=50, max_user_daily_requests=50)
            svc_503 = RAGService(
                settings=Settings(
                    gemini_api_key="test-key",
                    gemini_embedding_dimensions=8,
                    rag_knowledge_db_path=db_path,
                    max_ai_retries=0,
                ),
                usage_tracker=tracker,
                embed_fn=lambda t, m, d: (_ for _ in ()).throw(_Err503("503")),
            )
            init_503 = svc_503.ensure_ne555_reference_pack_initialized()
            self.assertFalse(init_503["ready"])
            self.assertEqual(init_503["ingested"], 0)

            # 4. Successful idempotent initialization
            init_ok = svc.ensure_ne555_reference_pack_initialized()
            self.assertTrue(init_ok["ready"])
            self.assertEqual(init_ok["ingested"], 10)
            self.assertEqual(init_ok["total_chunks"], 10)
            first_embed_calls = embed_calls["count"]

            # 5. Repeated initialization + restart reuse persisted chunks with 0 embedding calls
            svc_restarted = RAGService(settings=cfg, embed_fn=_counting_embed)
            self.assertTrue(svc_restarted.get_readiness_status()["ready"])
            init_repeat = svc_restarted.ensure_ne555_reference_pack_initialized()
            self.assertTrue(init_repeat["ready"])
            self.assertEqual(init_repeat["ingested"], 0)
            self.assertEqual(init_repeat["reason"], "already_initialized")
            self.assertEqual(embed_calls["count"], first_embed_calls)

            # 6. Concurrent SQLite searches succeed cleanly
            with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
                futures = [
                    pool.submit(
                        svc_restarted.retrieve,
                        "NE555 pin 4 reset",
                        top_k=2,
                        component_family="NE555",
                    )
                    for _ in range(8)
                ]
                for fut in futures:
                    hits = fut.result()
                    self.assertGreaterEqual(len(hits), 1)
                    self.assertEqual(hits[0].citation.source_type, KnowledgeSourceType.STRUCTURED_REFERENCE)
                    self.assertIsNone(hits[0].citation.page_number)

    def test_postgres_knowledge_store_parameterized_sql_and_similarity(self):
        import json
        from app.services.knowledge_store import PostgresKnowledgeStore
        from app.services.postgres import PostgresDatabase

        knowledge_rows: dict[str, tuple] = {}
        cache_rows: dict[str, tuple] = {}
        executed_sql: list[str] = []

        class _FakeCursor:
            def __init__(self, rows):
                self._rows = rows

            def fetchall(self):
                return list(self._rows)

            def fetchone(self):
                return self._rows[0] if self._rows else None

        class _FakeConn:
            def execute(self, sql, params=None):
                executed_sql.append(sql)
                normalized = " ".join(sql.split())
                if normalized.startswith("INSERT INTO circuit_doc_knowledge"):
                    chunk_id = params[0]
                    knowledge_rows[chunk_id] = (
                        params[0],
                        params[1],
                        params[2],
                        params[3],
                        params[4],
                        params[5],
                        params[6],
                        params[7],
                        json.loads(params[8]),
                        json.loads(params[9]),
                        params[10],
                        params[11],
                    )
                    return _FakeCursor([])
                if normalized.startswith("SELECT chunk_id, page_number, section, content, metadata_json, embedding_json FROM circuit_doc_knowledge"):
                    if params:
                        fam = params[0]
                        rows = [
                            (r[0], r[4], r[5], r[7], r[8], r[9])
                            for r in knowledge_rows.values()
                            if r[3] == fam
                        ]
                    else:
                        rows = [
                            (r[0], r[4], r[5], r[7], r[8], r[9])
                            for r in knowledge_rows.values()
                        ]
                    return _FakeCursor(rows)
                if normalized.startswith("SELECT COUNT(*) FROM circuit_doc_knowledge"):
                    return _FakeCursor([(len(knowledge_rows),)])
                if normalized.startswith("SELECT chunk_id FROM circuit_doc_knowledge WHERE chunk_id = ANY"):
                    wanted = set(params[0])
                    return _FakeCursor([(cid,) for cid in knowledge_rows if cid in wanted])
                if normalized.startswith("INSERT INTO circuit_doc_embedding_cache"):
                    cache_rows[params[0]] = (json.loads(params[2]), params[3])
                    return _FakeCursor([])
                if normalized.startswith("SELECT embedding_json, embedding_dim FROM circuit_doc_embedding_cache"):
                    row = cache_rows.get(params[0])
                    return _FakeCursor([row] if row else [])
                return _FakeCursor([])

            def commit(self):
                pass

            def rollback(self):
                pass

            def close(self):
                pass

        db = PostgresDatabase(
            "postgresql://user:pass@localhost:5432/testdb",
            connect_fn=lambda url, connect_timeout=15: _FakeConn(),
        )
        pg_store = PostgresKnowledgeStore(db, expected_dimensions=8)
        svc = RAGService(
            settings=Settings(gemini_embedding_dimensions=8),
            store=pg_store,
            embed_fn=_topic_embedding,
        )
        count = svc.ingest_ne555_reference_pack()
        self.assertEqual(count, 10)
        self.assertEqual(pg_store.count_chunks(), 10)
        self.assertTrue(svc.get_readiness_status()["ready"])
        self.assertEqual(svc.get_readiness_status()["store_backend"], "postgres")

        # Repeated init skips existing chunks without calling embed_fn
        init_res = svc.ensure_ne555_reference_pack_initialized()
        self.assertTrue(init_res["ready"])
        self.assertEqual(init_res["ingested"], 0)
        self.assertEqual(init_res["reason"], "already_initialized")

        hits = svc.retrieve("NE555 astable frequency formula", top_k=2, component_family="NE555")
        self.assertEqual(len(hits), 2)
        self.assertEqual(hits[0].citation.source_type, KnowledgeSourceType.STRUCTURED_REFERENCE)
        self.assertIsNone(hits[0].citation.page_number)
        self.assertTrue(any("ON CONFLICT (chunk_id) DO UPDATE" in s for s in executed_sql))

    def test_postgres_advisory_lock_concurrent_initializers_and_timeout(self):
        import concurrent.futures
        import json
        import threading
        from app.services.knowledge_store import (
            KnowledgeLockTimeoutError,
            PostgresKnowledgeStore,
        )
        from app.services.postgres import PostgresDatabase

        knowledge_rows: dict[str, tuple] = {}
        cache_rows: dict[str, tuple] = {}
        state_lock = threading.Lock()
        held_locks: set[int] = set()
        lock_events: list[str] = []
        tx_sql_by_conn: dict[int, list[str]] = {}
        conn_counter = {"next": 0}

        class _FakeCursor:
            def __init__(self, rows):
                self._rows = rows

            def fetchall(self):
                return list(self._rows)

            def fetchone(self):
                return self._rows[0] if self._rows else None

        class _FakeConn:
            def __init__(self):
                with state_lock:
                    conn_counter["next"] += 1
                    self._cid = conn_counter["next"]
                    self._conn_locks: set[int] = set()
                    tx_sql_by_conn[self._cid] = []

            def execute(self, sql, params=None):
                normalized = " ".join(sql.split())
                with state_lock:
                    tx_sql_by_conn[self._cid].append(normalized)
                if normalized.startswith("SELECT pg_try_advisory_lock") or normalized.startswith("SELECT pg_advisory_unlock"):
                    raise AssertionError(f"Session-level advisory lock SQL must not be used: {normalized}")
                if normalized.startswith("SELECT pg_try_advisory_xact_lock"):
                    key = int(params[0])
                    with state_lock:
                        if key in held_locks:
                            return _FakeCursor([(False,)])
                        held_locks.add(key)
                        self._conn_locks.add(key)
                        lock_events.append("acquire_xact")
                        return _FakeCursor([(True,)])
                if normalized.startswith("INSERT INTO circuit_doc_knowledge"):
                    with state_lock:
                        knowledge_rows[params[0]] = (
                            params[0], params[1], params[2], params[3], params[4],
                            params[5], params[6], params[7], json.loads(params[8]),
                            json.loads(params[9]), params[10], params[11],
                        )
                    return _FakeCursor([])
                if normalized.startswith("SELECT COUNT(*) FROM circuit_doc_knowledge"):
                    with state_lock:
                        return _FakeCursor([(len(knowledge_rows),)])
                if normalized.startswith("SELECT chunk_id FROM circuit_doc_knowledge WHERE chunk_id = ANY"):
                    wanted = set(params[0])
                    with state_lock:
                        return _FakeCursor([(cid,) for cid in knowledge_rows if cid in wanted])
                if normalized.startswith("INSERT INTO circuit_doc_embedding_cache"):
                    with state_lock:
                        cache_rows[params[0]] = (json.loads(params[2]), params[3])
                    return _FakeCursor([])
                if normalized.startswith("SELECT embedding_json, embedding_dim FROM circuit_doc_embedding_cache"):
                    with state_lock:
                        row = cache_rows.get(params[0])
                    return _FakeCursor([row] if row else [])
                return _FakeCursor([])

            def _release_xact_locks(self, event_name: str):
                with state_lock:
                    for key in list(self._conn_locks):
                        held_locks.discard(key)
                        lock_events.append(event_name)
                    self._conn_locks.clear()

            def commit(self):
                self._release_xact_locks("release_commit")

            def rollback(self):
                self._release_xact_locks("release_rollback")

            def close(self):
                pass

        db = PostgresDatabase(
            "postgresql://user:pass@localhost:5432/testdb",
            connect_fn=lambda url, connect_timeout=15: _FakeConn(),
        )
        pg_store = PostgresKnowledgeStore(db, expected_dimensions=8)

        # 1. Lock timeout when another holder already holds the lock
        with pg_store.initialization_lock("ne555_slfs022k_ref", timeout_seconds=0.5):
            with self.assertRaises(KnowledgeLockTimeoutError):
                with pg_store.initialization_lock(
                    "ne555_slfs022k_ref",
                    timeout_seconds=0.02,
                    poll_interval_seconds=0.01,
                    sleep_fn=lambda _: None,
                ):
                    pass
        self.assertEqual(held_locks, set())

        # 2. Lock released reliably after embedding failure and on unhandled exception rollback
        with self.assertRaises(RuntimeError):
            with pg_store.initialization_lock("ne555_slfs022k_ref", timeout_seconds=1.0):
                raise RuntimeError("boom")
        self.assertEqual(held_locks, set())

        svc_fail = RAGService(
            settings=Settings(gemini_api_key="test-key", gemini_embedding_dimensions=8, max_ai_retries=0),
            store=pg_store,
            embed_fn=lambda t, m, d: (_ for _ in ()).throw(RuntimeError("503 down")),
            sleep_fn=lambda _: None,
        )
        res_fail = svc_fail.ensure_ne555_reference_pack_initialized()
        self.assertFalse(res_fail["ready"])
        self.assertEqual(held_locks, set())

        # 3. Two concurrent initializers: second waits, rechecks chunks, and makes 0 duplicate embeddings
        embed_calls = {"count": 0}
        embed_lock = threading.Lock()
        barrier = threading.Barrier(2)

        def _slow_embed(text: str, model: str, dims: int) -> list[float]:
            with embed_lock:
                embed_calls["count"] += 1
            return _topic_embedding(text, model, dims)

        tracker = AIUsageTracker(max_daily_requests=50, max_user_daily_requests=50)
        svc1 = RAGService(
            settings=Settings(gemini_api_key="test-key", gemini_embedding_dimensions=8),
            store=pg_store,
            usage_tracker=tracker,
            embed_fn=_slow_embed,
            sleep_fn=lambda _: None,
        )
        svc2 = RAGService(
            settings=Settings(gemini_api_key="test-key", gemini_embedding_dimensions=8),
            store=pg_store,
            usage_tracker=tracker,
            embed_fn=_slow_embed,
            sleep_fn=lambda _: None,
        )

        def _run_init(svc_inst):
            barrier.wait(timeout=2.0)
            return svc_inst.ensure_ne555_reference_pack_initialized(lock_timeout_seconds=2.0)

        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            r1, r2 = [f.result() for f in [pool.submit(_run_init, svc1), pool.submit(_run_init, svc2)]]

        self.assertTrue(r1["ready"])
        self.assertTrue(r2["ready"])
        self.assertEqual(r1["ingested"] + r2["ingested"], 10)
        self.assertEqual(embed_calls["count"], 10)
        self.assertEqual(tracker.daily_count, 10)
        self.assertEqual(held_locks, set())
        self.assertIn("acquire_xact", lock_events)
        self.assertIn("release_commit", lock_events)
        self.assertIn("release_rollback", lock_events)
        # Verify the lock acquisition and all 10 chunk upserts ran in the SAME connection/transaction
        upsert_cids = [
            cid
            for cid, stmts in tx_sql_by_conn.items()
            if any(s.startswith("INSERT INTO circuit_doc_knowledge") for s in stmts)
        ]
        self.assertEqual(len(upsert_cids), 1)
        same_tx_stmts = tx_sql_by_conn[upsert_cids[0]]
        self.assertTrue(any(s.startswith("SELECT pg_try_advisory_xact_lock") for s in same_tx_stmts))
        self.assertTrue(any(s.startswith("SELECT chunk_id FROM circuit_doc_knowledge") for s in same_tx_stmts))

    def test_resumable_init_after_503_and_quota_exhaustion_with_cache_reuse(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = str(Path(tmp) / "resume.db")
            cfg = Settings(
                gemini_api_key="test-key",
                gemini_embedding_dimensions=8,
                rag_knowledge_db_path=db_path,
                max_ai_retries=0,
            )

            class _Err503(Exception):
                status_code = 503

            attempts = {"count": 0}

            def _fail_on_fourth(text: str, model: str, dims: int) -> list[float]:
                attempts["count"] += 1
                if attempts["count"] == 4:
                    raise _Err503("Transient 503 on chunk 4")
                return _topic_embedding(text, model, dims)

            # 1. Fail on chunk 4 -> chunks 1..3 are already persisted
            tracker1 = AIUsageTracker(max_daily_requests=10, max_user_daily_requests=10)
            svc1 = RAGService(
                settings=cfg,
                usage_tracker=tracker1,
                embed_fn=_fail_on_fourth,
                sleep_fn=lambda _: None,
            )
            res1 = svc1.ensure_ne555_reference_pack_initialized()
            self.assertFalse(res1["ready"])
            self.assertEqual(res1["ingested"], 3)
            self.assertEqual(res1["failed"], 7)
            self.assertEqual(svc1.store.count_chunks(), 3)

            # 2. Daily quota exhaustion mid-resumption preserves completed chunks (4..6)
            tracker2 = AIUsageTracker(max_daily_requests=3, max_user_daily_requests=3)
            svc2 = RAGService(
                settings=cfg,
                usage_tracker=tracker2,
                embed_fn=_topic_embedding,
                sleep_fn=lambda _: None,
            )
            res2 = svc2.ensure_ne555_reference_pack_initialized()
            self.assertFalse(res2["ready"])
            self.assertEqual(res2["skipped_existing"], 3)
            self.assertEqual(res2["ingested"], 3)
            self.assertEqual(res2["failed"], 4)
            self.assertEqual(res2["reason"], "AIQuotaExceededError")
            self.assertEqual(svc2.store.count_chunks(), 6)

            # 3. Final resumption embeds only remaining 4 chunks (total 4 quota slots, not 10)
            tracker3 = AIUsageTracker(max_daily_requests=10, max_user_daily_requests=10)
            svc3 = RAGService(
                settings=cfg,
                usage_tracker=tracker3,
                embed_fn=_topic_embedding,
                sleep_fn=lambda _: None,
            )
            res3 = svc3.ensure_ne555_reference_pack_initialized()
            self.assertTrue(res3["ready"])
            self.assertEqual(res3["skipped_existing"], 6)
            self.assertEqual(res3["ingested"], 4)
            self.assertEqual(res3["failed"], 0)
            self.assertEqual(tracker3.daily_count, 4)

            # 4. Subsequent call consumes 0 quota
            res4 = svc3.ensure_ne555_reference_pack_initialized()
            self.assertTrue(res4["ready"])
            self.assertEqual(res4["ingested"], 0)
            self.assertEqual(tracker3.daily_count, 4)

    def test_postgres_write_failure_aborts_cleanly_rolls_back_and_does_not_swallow_bugs(self):
        import json
        import psycopg
        from app.services.knowledge_store import KnowledgeStoreError, PostgresKnowledgeStore
        from app.services.postgres import PostgresDatabase

        committed_knowledge: dict[str, tuple] = {}
        committed_cache: dict[str, tuple] = {}
        held_locks: set[int] = set()
        events: list[str] = []
        fail_mode: dict[str, str | None] = {"mode": None}
        write_attempts = {"count": 0}

        class _FakeCursor:
            def __init__(self, rows):
                self._rows = rows

            def fetchall(self):
                return list(self._rows)

            def fetchone(self):
                return self._rows[0] if self._rows else None

        class _FakeConn:
            def __init__(self):
                self._staged_knowledge: dict[str, tuple] = {}
                self._staged_cache: dict[str, tuple] = {}
                self._locks: set[int] = set()
                self._aborted = False

            def execute(self, sql, params=None):
                if self._aborted:
                    raise AssertionError("SQL executed on an aborted PostgreSQL transaction!")
                normalized = " ".join(sql.split())
                if normalized.startswith("SELECT pg_try_advisory_xact_lock"):
                    key = int(params[0])
                    if key in held_locks:
                        return _FakeCursor([(False,)])
                    held_locks.add(key)
                    self._locks.add(key)
                    return _FakeCursor([(True,)])
                if normalized.startswith("INSERT INTO circuit_doc_knowledge"):
                    write_attempts["count"] += 1
                    if fail_mode["mode"] == "pg_on_third" and write_attempts["count"] == 3:
                        self._aborted = True
                        raise psycopg.OperationalError("simulated write failure")
                    if fail_mode["mode"] == "bug":
                        raise TypeError("unexpected programming bug")
                    self._staged_knowledge[params[0]] = (
                        params[0], params[1], params[2], params[3], params[4],
                        params[5], params[6], params[7], json.loads(params[8]),
                        json.loads(params[9]), params[10], params[11],
                    )
                    return _FakeCursor([])
                if normalized.startswith("INSERT INTO circuit_doc_embedding_cache"):
                    if fail_mode["mode"] == "cache_pg_error":
                        self._aborted = True
                        raise psycopg.OperationalError("simulated cache write failure")
                    self._staged_cache[params[0]] = (json.loads(params[2]), params[3])
                    return _FakeCursor([])
                if normalized.startswith("SELECT COUNT(*) FROM circuit_doc_knowledge"):
                    return _FakeCursor([(len(committed_knowledge) + len(self._staged_knowledge),)])
                if normalized.startswith("SELECT chunk_id FROM circuit_doc_knowledge WHERE chunk_id = ANY"):
                    all_ids = set(committed_knowledge) | set(self._staged_knowledge)
                    return _FakeCursor([(cid,) for cid in params[0] if cid in all_ids])
                if normalized.startswith("SELECT embedding_json, embedding_dim FROM circuit_doc_embedding_cache"):
                    row = self._staged_cache.get(params[0]) or committed_cache.get(params[0])
                    return _FakeCursor([row] if row else [])
                return _FakeCursor([])

            def commit(self):
                if self._aborted:
                    raise AssertionError("Attempted to commit an aborted transaction!")
                committed_knowledge.update(self._staged_knowledge)
                committed_cache.update(self._staged_cache)
                for key in self._locks:
                    held_locks.discard(key)
                self._locks.clear()
                events.append("commit")

            def rollback(self):
                self._staged_knowledge.clear()
                self._staged_cache.clear()
                for key in self._locks:
                    held_locks.discard(key)
                self._locks.clear()
                events.append("rollback")

            def close(self):
                pass

        db = PostgresDatabase(
            "postgresql://user:pass@localhost:5432/testdb",
            connect_fn=lambda url, connect_timeout=15: _FakeConn(),
        )
        pg_store = PostgresKnowledgeStore(db, expected_dimensions=8)

        # 1. Direct write failure on embedding cache translates psycopg.Error -> KnowledgeStoreError with chaining
        fail_mode["mode"] = "cache_pg_error"
        with self.assertRaises(KnowledgeStoreError) as cm_cache:
            pg_store.set_cached_embedding("k1", "gemini-embedding-001", [0.1] * 8)
        self.assertIsInstance(cm_cache.exception.__cause__, psycopg.OperationalError)

        # 2. Seed 2 committed chunks first so we verify resumability after rollback
        fail_mode["mode"] = None
        svc = RAGService(
            settings=Settings(gemini_api_key="test-key", gemini_embedding_dimensions=8),
            store=pg_store,
            embed_fn=_topic_embedding,
            sleep_fn=lambda _: None,
        )
        meta, entries = svc._ne555_reference_metadata_and_entries()
        for idx, (slug, section, content) in enumerate(entries[:2]):
            pg_store.upsert_chunks([
                KnowledgeChunk(
                    chunk_id=f"{meta.doc_id}__{slug}",
                    doc_id=meta.doc_id,
                    content=content,
                    source_type=KnowledgeSourceType.STRUCTURED_REFERENCE,
                    page_number=None,
                    section=section,
                    chunk_index=idx,
                    metadata=meta,
                    embedding=_topic_embedding(content, "gemini-embedding-001", 8),
                )
            ])
        self.assertEqual(pg_store.count_chunks(), 2)

        # 3. psycopg.OperationalError on 3rd write rolls back the aborted transaction without querying it again
        events.clear()
        write_attempts["count"] = 0
        fail_mode["mode"] = "pg_on_third"
        res = svc.ensure_ne555_reference_pack_initialized()
        self.assertFalse(res["ready"])
        self.assertEqual(res["ingested"], 0)
        self.assertEqual(res["skipped_existing"], 2)
        self.assertEqual(res["total_chunks"], 2)
        self.assertEqual(res["reason"], "KnowledgeStoreError")
        self.assertEqual(held_locks, set())
        self.assertIsNone(pg_store._tx_conn.get())
        self.assertIn("rollback", events)

        # 4. Unexpected programming error (TypeError) is NOT swallowed and still rolls back + releases lock
        events.clear()
        fail_mode["mode"] = "bug"
        with self.assertRaises(TypeError):
            svc.ensure_ne555_reference_pack_initialized()
        self.assertEqual(held_locks, set())
        self.assertIsNone(pg_store._tx_conn.get())
        self.assertIn("rollback", events)

        # 5. Recovery succeeds and resumes from the 2 previously committed chunks
        fail_mode["mode"] = None
        res_ok = svc.ensure_ne555_reference_pack_initialized()
        self.assertTrue(res_ok["ready"])
        self.assertEqual(res_ok["skipped_existing"], 2)
        self.assertEqual(res_ok["ingested"], 8)
        self.assertEqual(res_ok["total_chunks"], 10)
