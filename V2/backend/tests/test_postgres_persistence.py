import concurrent.futures
import math
import os
import secrets
import threading
import unittest
from datetime import datetime, timedelta, timezone
from typing import Any, Optional
from unittest.mock import patch

from app.core.config import Settings
from app.main import create_app
from app.models.circuit import CircuitModel
from app.models.session import DiagnosticSession
from app.services.ai_usage import (
    AIQuotaExceededError,
    AIUsageIdentityError,
    AIUsageStoreUnavailableError,
    AIUsageTracker,
    PostgresDailyUsageTracker,
    _user_quota_doc_suffix,
    create_usage_tracker,
)
from app.services.postgres import PostgresConfigurationError, PostgresDatabase
from app.services.rate_limit import (
    InMemoryRateLimiter,
    PostgresRateLimiter,
    RateLimitExceededError,
    RateLimitIdentityError,
    RateLimitStoreUnavailableError,
    _user_bucket_key,
    create_rate_limiter,
)
from app.services.session_store import (
    InMemorySessionStore,
    PostgresSessionStore,
    SessionConflictError,
    SessionExpiredError,
    SessionNotFoundError,
    SessionStoreError,
    SessionStoreUnavailableError,
    create_session_store,
    generate_session_id,
)


def _sample_session(session_id: Optional[str] = None) -> DiagnosticSession:
    return DiagnosticSession(
        session_id=session_id or generate_session_id(),
        owner_id="guest_test_owner_0001",
        problem_description="NE555 astable LED not blinking",
        detected_circuit=CircuitModel(topology="NE555 astable", variant="NE555"),
    )


class _StubPerc:
    pass


class _StubDiag:
    pass


class _FakeResult:
    def __init__(self, row: Any = None) -> None:
        self._row = row

    def fetchone(self) -> Any:
        return self._row


class _FakePgState:
    """Thread-safe in-memory simulation of the three PostgreSQL tables and row locks."""

    def __init__(self) -> None:
        self.tx_lock = threading.RLock()
        self.sessions: dict[str, dict[str, Any]] = {}
        self.usage: dict[str, dict[str, Any]] = {}
        self.rate_limits: dict[str, dict[str, Any]] = {}
        self.rate_limit_delete_calls: int = 0
        self.fail_next: Optional[Exception] = None


class _FakePgConnection:
    def __init__(self, state: _FakePgState) -> None:
        self._state = state

    def execute(self, sql: str, params: tuple[Any, ...] = ()) -> _FakeResult:
        if self._state.fail_next is not None:
            raise self._state.fail_next
        norm = " ".join(sql.split())

        if norm.startswith("CREATE TABLE IF NOT EXISTS") or norm.startswith("CREATE INDEX IF NOT EXISTS"):
            return _FakeResult()

        # --- circuit_doc_sessions ---
        if norm.startswith("INSERT INTO circuit_doc_sessions"):
            session_id, version, payload, created_at, updated_at, expires_at = params
            if session_id in self._state.sessions:
                return _FakeResult(None)
            self._state.sessions[session_id] = {
                "session_id": session_id,
                "version": version,
                "payload": payload,
                "created_at": created_at,
                "updated_at": updated_at,
                "expires_at": expires_at,
            }
            return _FakeResult((session_id,))

        if norm.startswith("SELECT payload, expires_at FROM circuit_doc_sessions"):
            (session_id,) = params
            rec = self._state.sessions.get(session_id)
            if rec is None:
                return _FakeResult(None)
            return _FakeResult((rec["payload"], rec["expires_at"]))

        if norm.startswith("SELECT version, expires_at FROM circuit_doc_sessions"):
            (session_id,) = params
            rec = self._state.sessions.get(session_id)
            if rec is None:
                return _FakeResult(None)
            return _FakeResult((rec["version"], rec["expires_at"]))

        if norm.startswith("UPDATE circuit_doc_sessions"):
            version, payload, updated_at, expires_at, session_id = params
            rec = self._state.sessions[session_id]
            rec["version"] = version
            rec["payload"] = payload
            rec["updated_at"] = updated_at
            rec["expires_at"] = expires_at
            return _FakeResult()

        if norm.startswith("DELETE FROM circuit_doc_sessions WHERE session_id IN"):
            (cutoff,) = params
            expired_ids = [
                sid
                for sid, rec in self._state.sessions.items()
                if rec["expires_at"] <= cutoff
            ][:100]
            for sid in expired_ids:
                del self._state.sessions[sid]
            return _FakeResult()

        if norm.startswith("DELETE FROM circuit_doc_sessions"):
            (session_id,) = params
            self._state.sessions.pop(session_id, None)
            return _FakeResult()

        # --- ai_usage_daily ---
        if norm.startswith("INSERT INTO ai_usage_daily"):
            usage_key, usage_date, updated_at = params
            scope = "global" if "'global'" in norm else "user"
            if usage_key not in self._state.usage:
                self._state.usage[usage_key] = {
                    "usage_key": usage_key,
                    "usage_date": usage_date,
                    "scope": scope,
                    "count": 0,
                    "updated_at": updated_at,
                }
            return _FakeResult()

        if norm.startswith("SELECT count FROM ai_usage_daily"):
            (usage_key,) = params
            rec = self._state.usage.get(usage_key)
            return _FakeResult((rec["count"],) if rec is not None else None)

        if norm.startswith("UPDATE ai_usage_daily SET count ="):
            new_count, updated_at, usage_key = params
            self._state.usage[usage_key]["count"] = new_count
            self._state.usage[usage_key]["updated_at"] = updated_at
            return _FakeResult()

        # --- ai_rate_limits ---
        if norm.startswith("DELETE FROM ai_rate_limits WHERE expires_at <="):
            self._state.rate_limit_delete_calls += 1
            (cutoff,) = params
            expired_keys = [
                k for k, v in self._state.rate_limits.items() if v["expires_at"] <= cutoff
            ]
            for k in expired_keys:
                del self._state.rate_limits[k]
            return _FakeResult()

        if norm.startswith("INSERT INTO ai_rate_limits"):
            bucket_key, updated_at, expires_at, max_requests = params
            rec = self._state.rate_limits.get(bucket_key)
            if rec is None:
                self._state.rate_limits[bucket_key] = {
                    "bucket_key": bucket_key,
                    "count": 1,
                    "updated_at": updated_at,
                    "expires_at": expires_at,
                }
                return _FakeResult((1,))
            if rec["count"] < max_requests:
                rec["count"] += 1
                rec["updated_at"] = updated_at
                rec["expires_at"] = expires_at
                return _FakeResult((rec["count"],))
            return _FakeResult(None)

        raise AssertionError(f"Unexpected SQL in test fake: {norm}")

    def close(self) -> None:
        pass


class _FakePostgresDatabase(PostgresDatabase):
    def __init__(self, state: Optional[_FakePgState] = None) -> None:
        super().__init__("postgresql://fake:fake@localhost:5432/fake")
        self.state = state or _FakePgState()

    def connection(self):
        state = self.state

        class _Ctx:
            def __enter__(self_ctx):
                return _FakePgConnection(state)

            def __exit__(self_ctx, exc_type, exc, tb):
                return False

        return _Ctx()

    def transaction(self):
        state = self.state

        class _TxCtx:
            def __enter__(self_tx):
                state.tx_lock.acquire()
                self_tx._snapshot = (
                    {k: dict(v) for k, v in state.sessions.items()},
                    {k: dict(v) for k, v in state.usage.items()},
                    {k: dict(v) for k, v in state.rate_limits.items()},
                )
                return _FakePgConnection(state)

            def __exit__(self_tx, exc_type, exc, tb):
                try:
                    if exc_type is not None:
                        state.sessions, state.usage, state.rate_limits = self_tx._snapshot
                finally:
                    state.tx_lock.release()
                return False

        return _TxCtx()


class TestPostgresPersistence(unittest.TestCase):
    def _prod_pg_settings(self, **overrides) -> Settings:
        values = {
            "app_environment": "production",
            "session_store": "postgres",
            "database_url": "postgresql://user:secret@host/db?sslmode=require",
            "guest_cookie_secret": "production-test-secret-with-at-least-32-bytes",
            "guest_cookie_secure": True,
            "rate_limit_enabled": True,
            "iap_auth_required": False,
        }
        values.update(overrides)
        return Settings(**values)

    def test_missing_database_url_fails_closed(self):
        bad_cfg = self._prod_pg_settings(database_url=None)
        with self.assertRaises(PostgresConfigurationError):
            create_session_store(bad_cfg)
        with self.assertRaises(PostgresConfigurationError):
            create_usage_tracker(bad_cfg)
        with self.assertRaises(PostgresConfigurationError):
            create_rate_limiter(bad_cfg)
        with self.assertRaises(ValueError):
            create_app(
                settings=bad_cfg,
                gemini_service=_StubPerc(),
                diagnostic_service=_StubDiag(),
            )

    def test_factory_selection_creates_postgres_implementations(self):
        fake_db = _FakePostgresDatabase()
        cfg = self._prod_pg_settings()
        with patch(
            "app.services.session_store.PostgresDatabase", return_value=fake_db
        ):
            store = create_session_store(cfg)
        tracker = create_usage_tracker(cfg, store=store)
        limiter = create_rate_limiter(cfg, store=store)

        self.assertIsInstance(store, PostgresSessionStore)
        self.assertIsInstance(tracker, PostgresDailyUsageTracker)
        self.assertIsInstance(limiter, PostgresRateLimiter)
        self.assertIs(tracker._db, fake_db)
        self.assertIs(limiter._db, fake_db)

    def test_production_startup_validation_for_postgres(self):
        fake_db = _FakePostgresDatabase()
        pg_store = PostgresSessionStore(database_url=None, db=fake_db)
        pg_usage = PostgresDailyUsageTracker(database_url=None, db=fake_db)
        pg_limiter = PostgresRateLimiter(database_url=None, db=fake_db)

        # Valid public production PostgreSQL app
        app = create_app(
            settings=self._prod_pg_settings(),
            store=pg_store,
            usage_tracker=pg_usage,
            rate_limiter=pg_limiter,
            gemini_service=_StubPerc(),
            diagnostic_service=_StubDiag(),
        )
        self.assertIs(app.state.session_store, pg_store)

        # Wrong implementations rejected in production
        with self.assertRaisesRegex(ValueError, "PostgreSQL-backed session store"):
            create_app(
                settings=self._prod_pg_settings(),
                store=InMemorySessionStore(),
                usage_tracker=pg_usage,
                rate_limiter=pg_limiter,
                gemini_service=_StubPerc(),
                diagnostic_service=_StubDiag(),
            )

        with self.assertRaisesRegex(ValueError, "PostgreSQL-backed daily AI quota"):
            create_app(
                settings=self._prod_pg_settings(),
                store=pg_store,
                usage_tracker=AIUsageTracker(),
                rate_limiter=pg_limiter,
                gemini_service=_StubPerc(),
                diagnostic_service=_StubDiag(),
            )

        with self.assertRaisesRegex(ValueError, "PostgreSQL-backed rate-limit"):
            create_app(
                settings=self._prod_pg_settings(),
                store=pg_store,
                usage_tracker=pg_usage,
                rate_limiter=InMemoryRateLimiter(),
                gemini_service=_StubPerc(),
                diagnostic_service=_StubDiag(),
            )

        import os
        import tempfile
        from app.services.knowledge_store import SqliteKnowledgeStore
        from app.services.rag_service import RAGService

        with tempfile.TemporaryDirectory() as tmp:
            sqlite_rag = RAGService(
                settings=self._prod_pg_settings(),
                store=SqliteKnowledgeStore(
                    db_path=os.path.join(tmp, "bad_prod.db"),
                    expected_dimensions=8,
                ),
                usage_tracker=pg_usage,
            )
            with self.assertRaisesRegex(ValueError, "PostgreSQL-backed knowledge store"):
                create_app(
                    settings=self._prod_pg_settings(),
                    store=pg_store,
                    usage_tracker=pg_usage,
                    rate_limiter=pg_limiter,
                    rag_service=sqlite_rag,
                    gemini_service=_StubPerc(),
                    diagnostic_service=_StubDiag(),
                )

        # IAP_AUTH_REQUIRED=true still requires Firestore
        with self.assertRaisesRegex(ValueError, "IAP_AUTH_REQUIRED=true requires SESSION_STORE='firestore'"):
            create_app(
                settings=self._prod_pg_settings(iap_auth_required=True),
                store=pg_store,
                usage_tracker=pg_usage,
                rate_limiter=pg_limiter,
                gemini_service=_StubPerc(),
                diagnostic_service=_StubDiag(),
            )

        # Rate limiting mandatory in production
        with self.assertRaisesRegex(ValueError, "RATE_LIMIT_ENABLED=true"):
            create_app(
                settings=self._prod_pg_settings(rate_limit_enabled=False),
                store=pg_store,
                usage_tracker=pg_usage,
                rate_limiter=pg_limiter,
                gemini_service=_StubPerc(),
                diagnostic_service=_StubDiag(),
            )

    def test_postgres_session_store_crud_expiry_size_and_conflicts(self):
        fake_db = _FakePostgresDatabase()
        store = PostgresSessionStore(database_url=None, ttl_seconds=60, max_doc_bytes=4096, db=fake_db)

        s1 = store.create(_sample_session("sess_pg_0001"))
        self.assertEqual(s1.version, 1)

        with self.assertRaises(SessionConflictError):
            store.create(_sample_session("sess_pg_0001"))

        loaded = store.get("sess_pg_0001")
        self.assertEqual(loaded.session_id, "sess_pg_0001")

        updated = store.update(
            loaded.model_copy(update={"problem_description": "updated"}),
            expected_version=1,
        )
        self.assertEqual(updated.version, 2)

        with self.assertRaises(SessionConflictError):
            store.update(loaded, expected_version=1)

        with self.assertRaises(SessionNotFoundError):
            store.get("sess_pg_missing")

        # Expiry removes row and raises SessionExpiredError
        fake_db.state.sessions["sess_pg_0001"]["expires_at"] = datetime.now(timezone.utc) - timedelta(seconds=5)
        with self.assertRaises(SessionExpiredError):
            store.get("sess_pg_0001")
        self.assertNotIn("sess_pg_0001", fake_db.state.sessions)

        # Max doc size enforced
        oversized = _sample_session("sess_pg_big").model_copy(
            update={"problem_description": "x" * 5000}
        )
        with self.assertRaises(SessionStoreError):
            store.create(oversized)

    def test_postgres_daily_quota_and_concurrency(self):
        fake_db = _FakePostgresDatabase()
        fixed_now = datetime(2026, 12, 25, 18, 0, 0, tzinfo=timezone.utc)
        tracker = PostgresDailyUsageTracker(
            database_url=None,
            max_daily_requests=5,
            max_user_daily_requests=3,
            db=fake_db,
            now_fn=lambda: fixed_now,
        )

        with self.assertRaises(AIUsageIdentityError):
            tracker.reserve_daily_slot(user_id=None)

        # 6 concurrent requests by user_a (limit 3)
        def _reserve(uid: str) -> bool:
            try:
                tracker.reserve_daily_slot(user_id=uid)
                return True
            except AIQuotaExceededError:
                return False

        with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
            results_a = list(pool.map(_reserve, ["guest_user_a"] * 6))
        self.assertEqual(sum(results_a), 3)

        # Raw user ID must not appear in stored keys
        for key in fake_db.state.usage:
            self.assertNotIn("guest_user_a", key)

        # user_b can only reserve 2 more before hitting global limit of 5
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            results_b = list(pool.map(_reserve, ["guest_user_b"] * 4))
        self.assertEqual(sum(results_b), 2)

        rec = tracker.record_usage(
            provider="gemini",
            model_id="gemini-3.5-flash-lite",
            http_status=200,
            input_tokens=10,
            output_tokens=20,
        )
        self.assertEqual(rec.request_count, 5)
        self.assertEqual(len(tracker.get_records()), 1)

    def test_postgres_rate_limiter_concurrency_and_expiry_cleanup(self):
        fake_db = _FakePostgresDatabase()
        t0 = datetime(2026, 12, 25, 18, 0, 0, tzinfo=timezone.utc)
        current = [t0]
        limiter = PostgresRateLimiter(
            database_url=None,
            enabled=True,
            window_seconds=60,
            max_requests=4,
            db=fake_db,
            now_fn=lambda: current[0],
        )

        with self.assertRaises(RateLimitIdentityError):
            limiter.check_and_consume(user_id="", action="create_session")

        def _hit(_: int) -> bool:
            try:
                limiter.check_and_consume(user_id="guest_rate_1", action="create_session")
                return True
            except RateLimitExceededError:
                return False

        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(_hit, range(8)))
        self.assertEqual(sum(results), 4)

        # Advance past window * 2 expiry -> old bucket is cleaned up
        current[0] = t0 + timedelta(seconds=125)
        limiter.check_and_consume(user_id="guest_rate_1", action="create_session")
        self.assertEqual(len(fake_db.state.rate_limits), 1)

    def test_postgres_database_errors_fail_closed_without_leaking_url(self):
        secret_url = "postgresql://myuser:supersecretpass@ep-cool.neon.tech/neondb?sslmode=require"
        fake_db = _FakePostgresDatabase()
        store = PostgresSessionStore(database_url=None, db=fake_db)
        tracker = PostgresDailyUsageTracker(database_url=None, db=fake_db)
        limiter = PostgresRateLimiter(database_url=None, db=fake_db)

        fake_db.state.fail_next = RuntimeError(f"Connection failed to {secret_url}")

        with self.assertRaises(SessionStoreUnavailableError) as cm_s:
            store.get("sess_any")
        self.assertNotIn("supersecretpass", str(cm_s.exception))

        with self.assertRaises(AIUsageStoreUnavailableError) as cm_u:
            tracker.reserve_daily_slot(user_id="guest_1")
        self.assertNotIn("supersecretpass", str(cm_u.exception))

        with self.assertRaises(RateLimitStoreUnavailableError) as cm_r:
            limiter.check_and_consume(user_id="guest_1", action="create_session")
        self.assertNotIn("supersecretpass", str(cm_r.exception))

    def test_postgres_timeout_default_and_configurable(self):
        db_default = PostgresDatabase("postgresql://user:pass@localhost:5432/db")
        self.assertEqual(db_default._connect_timeout, 15)

        cfg = self._prod_pg_settings(database_connect_timeout_seconds=25)
        captured = {}

        def _fake_connect(dsn, *, connect_timeout):
            captured["connect_timeout"] = connect_timeout
            return _FakePgConnection(_FakePgState())

        db_custom = PostgresDatabase(
            cfg.database_url,
            connect_timeout=cfg.database_connect_timeout_seconds,
            connect_fn=_fake_connect,
        )
        with db_custom.connection():
            pass
        self.assertEqual(captured["connect_timeout"], 25)

    def test_postgres_session_create_cleans_up_bounded_expired_rows(self):
        fake_db = _FakePostgresDatabase()
        store = PostgresSessionStore(database_url=None, ttl_seconds=60, db=fake_db)

        past = datetime.now(timezone.utc) - timedelta(minutes=5)
        for i in range(120):
            sid = f"sess_expired_{i:03d}"
            fake_db.state.sessions[sid] = {
                "session_id": sid,
                "version": 1,
                "payload": "{}",
                "created_at": past,
                "updated_at": past,
                "expires_at": past,
            }

        store.create(_sample_session("sess_fresh_001"))
        # 120 expired - 100 bounded delete + 1 fresh = 21 remaining
        self.assertEqual(len(fake_db.state.sessions), 21)
        self.assertIn("sess_fresh_001", fake_db.state.sessions)

    def test_postgres_rate_limiter_throttles_cleanup(self):
        fake_db = _FakePostgresDatabase()
        t0 = datetime(2026, 12, 25, 18, 0, 0, tzinfo=timezone.utc)
        current = [t0]
        limiter = PostgresRateLimiter(
            database_url=None,
            enabled=True,
            window_seconds=60,
            max_requests=10,
            db=fake_db,
            now_fn=lambda: current[0],
        )

        # Multiple requests within the same interval trigger cleanup only once
        for _ in range(5):
            limiter.check_and_consume(user_id="guest_throttle", action="create_session")
            current[0] = current[0] + timedelta(seconds=2)
        self.assertEqual(fake_db.state.rate_limit_delete_calls, 1)

        # After interval elapses, cleanup runs once more
        current[0] = t0 + timedelta(seconds=65)
        limiter.check_and_consume(user_id="guest_throttle", action="create_session")
        self.assertEqual(fake_db.state.rate_limit_delete_calls, 2)


@unittest.skipUnless(
    os.getenv("TEST_DATABASE_URL"),
    "Optional PostgreSQL integration test requires TEST_DATABASE_URL.",
)
class TestPostgresIntegration(unittest.TestCase):
    def test_live_postgres_roundtrip(self):
        db_url = os.environ["TEST_DATABASE_URL"]
        db = PostgresDatabase(db_url)

        # 1. PostgresSessionStore: create, get, update, version conflict, cleanup
        store = PostgresSessionStore(database_url=db_url, ttl_seconds=120)
        session = _sample_session()
        try:
            created = store.create(session)
            loaded = store.get(created.session_id)
            self.assertEqual(loaded.session_id, created.session_id)
            self.assertEqual(loaded.version, 1)

            updated = store.update(
                loaded.model_copy(update={"problem_description": "live pg updated"}),
                expected_version=1,
            )
            self.assertEqual(updated.version, 2)

            with self.assertRaises(SessionConflictError):
                store.update(loaded, expected_version=1)
        finally:
            with db.transaction() as conn:
                conn.execute(
                    "DELETE FROM circuit_doc_sessions WHERE session_id = %s",
                    (session.session_id,),
                )

        # 2. PostgresDailyUsageTracker: global & per-user quotas, exhaustion, cleanup
        test_dt = datetime(2099, 1, 1, 12, 0, 0, tzinfo=timezone.utc)
        day_key = test_dt.date().isoformat()
        uid1 = f"test_pg_user1_{secrets.token_hex(8)}"
        uid2 = f"test_pg_user2_{secrets.token_hex(8)}"
        usage_keys = [
            day_key,
            f"{day_key}__user__{_user_quota_doc_suffix(uid1)}",
            f"{day_key}__user__{_user_quota_doc_suffix(uid2)}",
        ]
        tracker = PostgresDailyUsageTracker(
            database_url=db_url,
            max_daily_requests=3,
            max_user_daily_requests=2,
            now_fn=lambda: test_dt,
        )
        try:
            self.assertEqual(tracker.reserve_daily_slot(user_id=uid1), 1)
            self.assertEqual(tracker.reserve_daily_slot(user_id=uid1), 2)
            with self.assertRaises(AIQuotaExceededError):
                tracker.reserve_daily_slot(user_id=uid1)

            self.assertEqual(tracker.reserve_daily_slot(user_id=uid2), 3)
            with self.assertRaises(AIQuotaExceededError):
                tracker.reserve_daily_slot(user_id=uid2)
        finally:
            with db.transaction() as conn:
                conn.execute(
                    "DELETE FROM ai_usage_daily WHERE usage_key = ANY(%s)",
                    (usage_keys,),
                )

        # 3. PostgresRateLimiter: allow within limit, reject excess, cleanup
        rl_now = datetime.now(timezone.utc)
        rl_user = f"test_pg_rl_{secrets.token_hex(8)}"
        rl_action = f"test_action_{secrets.token_hex(4)}"
        window_id = int(math.floor(rl_now.timestamp() / 60))
        bucket_key = f"{_user_bucket_key(rl_user)}__{rl_action}__{window_id}"
        limiter = PostgresRateLimiter(
            database_url=db_url,
            enabled=True,
            window_seconds=60,
            max_requests=2,
            now_fn=lambda: rl_now,
        )
        try:
            limiter.check_and_consume(user_id=rl_user, action=rl_action)
            limiter.check_and_consume(user_id=rl_user, action=rl_action)
            with self.assertRaises(RateLimitExceededError):
                limiter.check_and_consume(user_id=rl_user, action=rl_action)
        finally:
            with db.transaction() as conn:
                conn.execute(
                    "DELETE FROM ai_rate_limits WHERE bucket_key = %s",
                    (bucket_key,),
                )
