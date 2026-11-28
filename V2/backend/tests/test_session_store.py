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


if __name__ == "__main__":
    unittest.main()
