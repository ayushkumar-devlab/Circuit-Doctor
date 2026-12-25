import time
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from app.core.config import Settings
from app.models.circuit import CircuitModel
from app.models.session import DiagnosticSession
from app.services.session_store import (
    FirestoreSessionStore,
    InMemorySessionStore,
    SessionConflictError,
    SessionExpiredError,
    SessionNotFoundError,
    SessionStoreError,
    SessionStoreUnavailableError,
    SqliteSessionStore,
    create_session_store,
    generate_session_id,
)


def _sample_session(session_id: str | None = None) -> DiagnosticSession:
    return DiagnosticSession(
        session_id=session_id or generate_session_id(),
        problem_description="555 timer LED not blinking",
        detected_circuit=CircuitModel(topology="NE555 astable", variant="NE555"),
    )


class _FakeSnapshot:
    def __init__(self, data: dict | None):
        self._data = data
        self.exists = data is not None

    def to_dict(self):
        return dict(self._data) if self._data is not None else None


class _FakeDocRef:
    def __init__(self, backing: dict, doc_id: str):
        self._backing = backing
        self._doc_id = doc_id

    def create(self, data: dict):
        if self._doc_id in self._backing:
            raise RuntimeError("Already exists")
        self._backing[self._doc_id] = dict(data)

    def get(self):
        return _FakeSnapshot(self._backing.get(self._doc_id))

    def set(self, data: dict):
        self._backing[self._doc_id] = dict(data)

    def delete(self):
        self._backing.pop(self._doc_id, None)


class _FakeCollection:
    def __init__(self, backing: dict):
        self._backing = backing

    def document(self, doc_id: str):
        return _FakeDocRef(self._backing, doc_id)


class _FakeFirestoreClient:
    def __init__(self):
        self.collections: dict[str, dict] = {}

    def collection(self, name: str):
        backing = self.collections.setdefault(name, {})
        return _FakeCollection(backing)


class TestSessionStore(unittest.TestCase):
    def test_unguessable_session_id(self):
        ids = {generate_session_id() for _ in range(20)}
        self.assertEqual(len(ids), 20)
        for sid in ids:
            self.assertTrue(sid.startswith("sess_"))
            self.assertGreaterEqual(len(sid), 32)

    def test_memory_store_crud_isolation_and_conflict(self):
        store = InMemorySessionStore(ttl_seconds=60)
        s1 = store.create(_sample_session("sess_iso_0001"))
        s2 = store.create(_sample_session("sess_iso_0002"))

        fetched1 = store.get(s1.session_id)
        self.assertEqual(fetched1.version, 1)
        self.assertEqual(store.get(s2.session_id).session_id, s2.session_id)

        # Mutating returned copy does not mutate stored copy
        fetched1.problem_description = "mutated locally"
        self.assertEqual(store.get(s1.session_id).problem_description, "555 timer LED not blinking")

        # Update succeeds with matching version
        updated = store.update(fetched1, expected_version=1)
        self.assertEqual(updated.version, 2)
        self.assertEqual(store.get(s1.session_id).problem_description, "mutated locally")

        # Stale version raises SessionConflictError
        with self.assertRaises(SessionConflictError):
            store.update(fetched1, expected_version=1)

        with self.assertRaises(SessionNotFoundError):
            store.get("sess_does_not_exist")

    def test_memory_store_expiration(self):
        store = InMemorySessionStore(ttl_seconds=1)
        s = store.create(_sample_session("sess_exp_0001"))
        time.sleep(1.05)
        with self.assertRaises(SessionExpiredError):
            store.get(s.session_id)

    def test_firestore_store_serialization_conflict_and_expiry(self):
        fake_client = _FakeFirestoreClient()
        store = FirestoreSessionStore(
            collection_name="test_sessions",
            ttl_seconds=60,
            max_doc_bytes=50_000,
            client=fake_client,
        )
        s = store.create(_sample_session("sess_fs_0001"))
        got = store.get(s.session_id)
        self.assertEqual(got.version, 1)

        got.problem_description = "updated in firestore"
        updated = store.update(got, expected_version=1)
        self.assertEqual(updated.version, 2)

        with self.assertRaises(SessionConflictError):
            store.update(got, expected_version=1)

        # Force expiry in backing store
        fake_client.collections["test_sessions"][s.session_id]["expires_at"] = (
            datetime.now(timezone.utc) - timedelta(seconds=5)
        )
        with self.assertRaises(SessionExpiredError):
            store.get(s.session_id)

    def test_firestore_doc_size_limit_and_no_silent_fallback(self):
        fake_client = _FakeFirestoreClient()
        tiny_store = FirestoreSessionStore(
            collection_name="test_sessions",
            ttl_seconds=60,
            max_doc_bytes=50,
            client=fake_client,
        )
        with self.assertRaises(SessionStoreError):
            tiny_store.create(_sample_session("sess_fs_too_big"))

        # Selecting firestore when package/ADC unavailable must fail clearly, not fall back
        cfg = Settings(
            gemini_api_key=None,
            gemini_model_id="gemini-3.8-flash",
            gemini_max_output_tokens=1024,
            gemini_timeout_seconds=10.0,
            max_image_bytes=1024,
            session_store="firestore",
            firestore_collection="test_sessions",
            session_ttl_seconds=60,
            cors_origins=("http://localhost:5173",),
            enable_api_docs=True,
            max_problem_length=2000,
            max_specs_bytes=16384,
            max_session_doc_bytes=900000,
        )
        with patch("google.cloud.firestore.Client", side_effect=RuntimeError("No ADC")):
            with self.assertRaises(SessionStoreUnavailableError):
                create_session_store(cfg)

    def test_firestore_backend_errors_raise_unavailable(self):
        class _BrokenClient:
            def collection(self, name: str):
                raise RuntimeError("Network error")

        store = FirestoreSessionStore(
            collection_name="test_sessions",
            ttl_seconds=60,
            max_doc_bytes=50_000,
            client=_BrokenClient(),
        )
        with self.assertRaises(SessionStoreUnavailableError):
            store.create(_sample_session("sess_fs_err_0001"))
        with self.assertRaises(SessionStoreUnavailableError):
            store.get("sess_fs_err_0001")

    def test_sqlite_store_conflict_and_expiry(self):
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmpdir:
            db_path = str(Path(tmpdir) / "sessions.db")
            store = SqliteSessionStore(db_path=db_path, ttl_seconds=60)
            s = _sample_session("sess_sqlite_0001")
            created = store.create(s)
            self.assertEqual(created.version, 1)

            updated = store.update(created, expected_version=1)
            self.assertEqual(updated.version, 2)
            with self.assertRaises(SessionConflictError):
                store.update(created, expected_version=1)

            # Expired session raises SessionExpiredError
            exp_store = SqliteSessionStore(db_path=db_path, ttl_seconds=1)
            s2 = _sample_session("sess_sqlite_exp1")
            exp_store.create(s2)
            time.sleep(1.1)
            with self.assertRaises(SessionExpiredError):
                exp_store.get("sess_sqlite_exp1")

    def test_sqlite_session_survives_backend_restart_and_preserves_report(self):
        import io
        import sqlite3
        import tempfile
        from pathlib import Path
        from fastapi.testclient import TestClient
        from PIL import Image
        from app.main import create_app
        from app.services.ai_usage import AIProviderUnavailableError

        class _Failing503Gemini:
            def perceive_circuit(self, raw_image_bytes: bytes, problem_description: str):
                raise AIProviderUnavailableError("Gemini unavailable")

        buf = io.BytesIO()
        Image.new("RGB", (16, 16), color=(0, 128, 0)).save(buf, format="PNG")
        png_bytes = buf.getvalue()

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmpdir:
            db_path = str(Path(tmpdir) / "restart_test.db")
            cfg = Settings(
                gemini_api_key="test-secret-key-never-stored",
                session_store="sqlite",
                sqlite_db_path=db_path,
                rate_limit_enabled=False,
                guest_cookie_secret="test-only-guest-cookie-secret-for-restart-test",
            )

            # 1. First backend instance: create session (503) -> manual circuit -> confirm -> submit T1
            app1 = create_app(settings=cfg, gemini_service=_Failing503Gemini())
            client1 = TestClient(app1)
            r_503 = client1.post(
                "/api/sessions",
                files={"image": ("c.png", png_bytes, "image/png")},
                data={"problem": "Check NE555 restart recovery"},
            )
            self.assertEqual(r_503.status_code, 503)
            sid = r_503.json()["session_id"]

            manual_model = {
                "topology": "NE555 astable",
                "variant": "NE555",
                "vcc_volts": 5.0,
                "vcc_tolerance_pct": 5.0,
                "components": [
                    {"name": "U1", "kind": "IC", "tag": "STUDENT_ENTERED"},
                    {"name": "RA", "kind": "resistor", "value": 10.0, "unit": "kOhm", "tolerance_pct": 5.0, "tag": "STUDENT_ENTERED"},
                    {"name": "RB", "kind": "resistor", "value": 47.0, "unit": "kOhm", "tolerance_pct": 5.0, "tag": "STUDENT_ENTERED"},
                    {"name": "C1", "kind": "capacitor", "value": 10.0, "unit": "uF", "tolerance_pct": 10.0, "tag": "STUDENT_ENTERED"},
                    {"name": "C2", "kind": "capacitor", "value": 10.0, "unit": "nF", "tolerance_pct": 10.0, "tag": "STUDENT_ENTERED"},
                ],
                "connections": [
                    {"from_node": "U1.pin_8", "to_node": "VCC", "tag": "STUDENT_ENTERED"},
                    {"from_node": "U1.pin_4", "to_node": "VCC", "tag": "STUDENT_ENTERED"},
                    {"from_node": "U1.pin_1", "to_node": "GND", "tag": "STUDENT_ENTERED"},
                ],
            }
            self.assertEqual(
                client1.post(f"/api/sessions/{sid}/manual-circuit", json={"circuit_model": manual_model}).status_code,
                200,
            )
            self.assertEqual(
                client1.post(
                    f"/api/sessions/{sid}/confirm",
                    json={"circuit_model": manual_model, "manual_only": True},
                ).status_code,
                200,
            )
            self.assertEqual(
                client1.post(
                    f"/api/sessions/{sid}/observations",
                    json={"test_id": "T1", "measured_value": 5.0, "unit": "V"},
                ).status_code,
                200,
            )

            # 2. Simulate full backend restart with a brand-new create_app() instance
            app2 = create_app(settings=cfg, gemini_service=_Failing503Gemini())
            client2 = TestClient(app2)
            guest_cookie_name = cfg.guest_cookie_name
            guest_cookie = client1.cookies.get(guest_cookie_name)
            self.assertIsNotNone(guest_cookie)
            client2.cookies.set(guest_cookie_name, guest_cookie)

            r_get = client2.get(f"/api/sessions/{sid}")
            self.assertEqual(r_get.status_code, 200)
            body = r_get.json()
            self.assertEqual(body["confirmed_circuit"]["variant"], "NE555")
            self.assertEqual(body["confirmed_circuit"]["vcc_volts"], 5.0)
            self.assertEqual(len(body["confirmed_circuit"]["components"]), 5)
            self.assertEqual(len(body["observations"]), 1)
            self.assertTrue(any(t["test_id"] == "T2" and not t["completed"] for t in body["tests"]))

            r_rep = client2.get(f"/api/sessions/{sid}/report")
            self.assertEqual(r_rep.status_code, 200)
            self.assertEqual(len(r_rep.json()["measurements"]), 1)
            self.assertTrue(r_rep.json()["software_analysis"]["supported"])

            # Verify no API keys/secrets are stored in SQLite
            with sqlite3.connect(db_path) as conn:
                raw_rows = conn.execute("SELECT payload FROM sessions").fetchall()
            joined_db = "\n".join(r[0] for r in raw_rows)
            self.assertNotIn("test-secret-key-never-stored", joined_db)


if __name__ == "__main__":
    unittest.main()
