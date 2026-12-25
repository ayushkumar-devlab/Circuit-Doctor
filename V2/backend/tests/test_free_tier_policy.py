import io
import unittest
from datetime import datetime, timezone
from email.utils import format_datetime
from types import SimpleNamespace

import httpx

from fastapi.testclient import TestClient
from PIL import Image

from app.core.config import Settings
from app.main import create_app
from app.models.circuit import CircuitModel, ClaimTag, ComponentSpec
from app.models.hypothesis import Hypothesis, HypothesisStatus, HypothesisUpdateProposal
from app.models.perception import CircuitPerceptionResponse, TopologyAssessment
from app.models.session import TestStep
from app.services.ai_usage import (
    AIUsageIdentityError,
    AIQuotaExceededError,
    AIRateLimitError,
    AIUsageTracker,
    call_with_bounded_retry,
    scoped_usage_user,
)
from app.services.gemini_service import CircuitPerceptionResult
from app.services.session_store import InMemorySessionStore


def _png_bytes() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (20, 20), color=(20, 100, 50)).save(buf, format="PNG")
    return buf.getvalue()


class _StubPerc:
    def perceive_circuit(self, raw_image_bytes: bytes, problem_description: str):
        model = CircuitModel(
            topology="NE555 astable",
            variant="NE555",
            vcc_volts=9.0,
            vcc_tolerance_pct=2.0,
            components=[ComponentSpec(name="U1", kind="IC", confidence=0.9, tag=ClaimTag.OBSERVED)],
            confirmed_by_student=False,
        )
        perc = CircuitPerceptionResponse(
            topology=TopologyAssessment(
                proposed_type="NE555 astable",
                confidence=0.8,
                supporting_evidence="Timer IC",
            ),
            overall_confidence=0.8,
            overall_confidence_explanation="Stub",
        )
        return CircuitPerceptionResult(perception=perc, circuit_model=model, model_id="gemini-3.8-flash")


class _StubDiag:
    def generate_initial_diagnosis(self, *, problem_description: str, confirmed_circuit: CircuitModel):
        hyps = [
            Hypothesis(
                id="H1",
                title="Reset low",
                evidence_summary="Unclear",
                tag=ClaimTag.ASSUMED,
                status=HypothesisStatus.OPEN,
            )
        ]
        t1 = TestStep(
            test_id="T1",
            objective="Check Pin 4",
            instrument="DMM",
            test_point="Pin 4 to GND",
            procedure=["Measure Pin 4"],
            expected_result_text="9.0 V",
            expected_numeric=9.0,
            expected_unit="V",
            tolerance_pct=2.0,
            tolerance_justification="Explicit ±2%",
            safety="Check polarity.",
            investigates_hypothesis_ids=["H1"],
        )
        return hyps, t1, "Start with T1"

    def generate_followup_diagnosis(self, **kwargs):
        return (
            [
                HypothesisUpdateProposal(
                    hypothesis_id="H1",
                    proposed_status=HypothesisStatus.ELIMINATED,
                    reason="Pin 4 OK",
                )
            ],
            None,
            "Follow-up done.",
        )


class TestFreeTierPolicy(unittest.TestCase):
    def test_guest_daily_quotas_are_independent_and_global_limit_spans_guests(self):
        tracker = AIUsageTracker(max_daily_requests=2, max_user_daily_requests=1)

        class _QuotaPerceptionService:
            def __init__(self):
                self.calls = 0

            def perceive_circuit(self, raw_image_bytes: bytes, problem_description: str):
                tracker.reserve_daily_slot()
                self.calls += 1
                return _StubPerc().perceive_circuit(raw_image_bytes, problem_description)

        cfg = Settings(
            session_store="memory",
            gemini_api_key="test-key",
            max_daily_ai_requests=2,
            max_user_daily_ai_requests=1,
            rate_limit_enabled=False,
            guest_cookie_secret="test-guest-daily-quota-secret-at-least-32-bytes",
        )
        perception = _QuotaPerceptionService()
        app = create_app(
            settings=cfg,
            store=InMemorySessionStore(),
            gemini_service=perception,
            diagnostic_service=_StubDiag(),
            usage_tracker=tracker,
        )
        guest_a = TestClient(app)
        guest_b = TestClient(app)
        guest_c = TestClient(app)

        first_a = guest_a.post(
            "/api/sessions",
            files={"image": ("c.png", _png_bytes(), "image/png")},
            data={"problem": "Guest A first request", "owner_id": "spoofed-guest-b"},
            headers={"X-Guest-ID": "spoofed-guest-b", "X-Owner-ID": "spoofed-guest-b"},
        )
        self.assertEqual(first_a.status_code, 201)
        self.assertEqual(tracker.daily_count, 1)

        second_a = guest_a.post(
            "/api/sessions",
            files={"image": ("c.png", _png_bytes(), "image/png")},
            data={"problem": "Guest A exceeds per-guest limit", "owner_id": "spoofed-guest-b"},
            headers={"X-Guest-ID": "spoofed-guest-b", "X-Owner-ID": "spoofed-guest-b"},
        )
        self.assertEqual(second_a.status_code, 429)
        self.assertEqual(perception.calls, 1)

        first_b = guest_b.post(
            "/api/sessions",
            files={"image": ("c.png", _png_bytes(), "image/png")},
            data={"problem": "Guest B independent quota", "owner_id": "spoofed-guest-a"},
            headers={"X-Guest-ID": "spoofed-guest-a", "X-Owner-ID": "spoofed-guest-a"},
        )
        self.assertEqual(first_b.status_code, 201)
        self.assertEqual(tracker.daily_count, 2)

        first_c = guest_c.post(
            "/api/sessions",
            files={"image": ("c.png", _png_bytes(), "image/png")},
            data={"problem": "Guest C hits global limit"},
        )
        self.assertEqual(first_c.status_code, 429)
        self.assertEqual(perception.calls, 2)
        self.assertEqual(tracker.daily_count, 2)

    def test_demo_and_manual_only_observations_consume_no_ai_quota(self):
        tracker = AIUsageTracker(max_daily_requests=5, max_user_daily_requests=2)

        class _NeverAI:
            def perceive_circuit(self, *_args, **_kwargs):
                raise AssertionError("Demo/manual workflow must not call perception AI")

        class _NeverDiagnostic:
            def generate_initial_diagnosis(self, **_kwargs):
                raise AssertionError("Demo/manual workflow must not call diagnostic AI")

            def generate_followup_diagnosis(self, **_kwargs):
                raise AssertionError("Demo/manual workflow must not call diagnostic AI")

        cfg = Settings(
            session_store="memory",
            rate_limit_enabled=False,
            guest_cookie_secret="test-demo-zero-quota-secret-at-least-32-bytes-long",
        )
        store = InMemorySessionStore()
        app = create_app(
            settings=cfg,
            store=store,
            gemini_service=_NeverAI(),
            diagnostic_service=_NeverDiagnostic(),
            usage_tracker=tracker,
        )
        client = TestClient(app)
        demo = client.post("/api/sessions/demo")
        self.assertEqual(demo.status_code, 201)
        session_id = demo.json()["session_id"]
        session_before = store.get(session_id)
        self.assertEqual(session_before.ai_request_count, 0)
        self.assertEqual(session_before.diagnostic_mode, "manual_only")
        self.assertIsNone(session_before.confirmed_circuit)
        self.assertEqual(session_before.initial_diagnosis_state, "pending")
        self.assertEqual(demo.json()["tests"], [])
        self.assertEqual(len(demo.json()["detected_circuit"]["connections"]), 12)
        self.assertTrue(demo.json()["software_analysis"]["supported"])

        other_guest = TestClient(app)
        self.assertEqual(
            other_guest.get(f"/api/sessions/{session_id}").status_code, 404
        )
        self.assertEqual(
            other_guest.get(f"/api/sessions/{session_id}/report").status_code, 404
        )

        confirmed = client.post(
            f"/api/sessions/{session_id}/confirm",
            json={
                "circuit_model": demo.json()["detected_circuit"],
                "manual_only": True,
            },
        )
        self.assertEqual(confirmed.status_code, 200)
        first_test = confirmed.json()["first_test"]

        observation = client.post(
            f"/api/sessions/{session_id}/observations",
            json={
                "test_id": first_test["test_id"],
                "measured_value": first_test["expected_numeric"],
                "unit": first_test["expected_unit"],
            },
        )
        self.assertEqual(observation.status_code, 200)
        self.assertEqual(tracker.daily_count, 0)
        self.assertEqual(store.get(session_id).ai_request_count, 0)
        report = client.get(f"/api/sessions/{session_id}/report")
        self.assertEqual(report.status_code, 200)
        self.assertEqual(report.json()["circuit_source"], "demo_example")
        self.assertEqual(len(report.json()["connections"]), 12)
        self.assertEqual(len(report.json()["measurements"]), 1)

    def test_daily_quota_requires_a_verified_identity(self):
        memory_tracker = AIUsageTracker()
        with self.assertRaises(AIUsageIdentityError):
            memory_tracker.reserve_daily_slot()

        from app.services.ai_usage import FirestoreDailyUsageTracker

        class _ShouldNotBeUsedClient:
            def collection(self, _name):
                raise AssertionError("Quota identity must be checked before Firestore access")

        firestore_tracker = FirestoreDailyUsageTracker(client=_ShouldNotBeUsedClient())
        with self.assertRaises(AIUsageIdentityError):
            firestore_tracker.reserve_daily_slot()

    def test_daily_budget_exhaustion_returns_429(self):
        import json
        from app.services.gemini_service import GeminiService

        valid_perc_json = json.dumps({
            "components": [
                {
                    "component_id": "U1",
                    "component_type": "IC",
                    "visible_label": "NE555",
                    "interpreted_value": None,
                    "unit": None,
                    "confidence": 0.9,
                    "evidence": "8-pin DIP IC",
                    "classification": "OBSERVED",
                }
            ],
            "connections": [],
            "topology": {
                "proposed_type": "NE555 astable",
                "confidence": 0.8,
                "supporting_evidence": "Timer IC",
                "alternative_interpretations": [],
            },
            "missing_information": [],
            "overall_confidence": 0.8,
            "overall_confidence_explanation": "Clear",
        })
        tracker = AIUsageTracker(max_daily_requests=1)
        cfg = Settings(
            gemini_api_key="test-key",
            max_daily_ai_requests=1,
            max_ai_requests_per_session=5,
        )
        fake_client = SimpleNamespace(
            interactions=SimpleNamespace(
                create=lambda **kw: SimpleNamespace(output_text=valid_perc_json)
            )
        )
        gemini_svc = GeminiService(
            settings=cfg,
            client_factory=lambda k, t: fake_client,
            usage_tracker=tracker,
        )
        app = create_app(
            settings=cfg,
            store=InMemorySessionStore(),
            gemini_service=gemini_svc,
            diagnostic_service=_StubDiag(),
        )
        app.state.session_service._usage_tracker = tracker
        client = TestClient(app)

        r1 = client.post(
            "/api/sessions",
            files={"image": ("c.png", _png_bytes(), "image/png")},
            data={"problem": "First request"},
        )
        self.assertEqual(r1.status_code, 201)
        self.assertEqual(tracker.daily_count, 1)  # no double-counting

        r2 = client.post(
            "/api/sessions",
            files={"image": ("c.png", _png_bytes(), "image/png")},
            data={"problem": "Second request exceeds daily budget"},
        )
        self.assertEqual(r2.status_code, 429)
        self.assertIn("Daily application AI request budget", r2.json()["detail"])

    def test_session_followup_limit_preserves_deterministic_verdict(self):
        cfg = Settings(
            max_daily_ai_requests=30,
            max_ai_requests_per_session=5,
            max_followup_ai_requests_per_session=0,
        )
        app = create_app(
            settings=cfg,
            store=InMemorySessionStore(),
            gemini_service=_StubPerc(),
            diagnostic_service=_StubDiag(),
        )
        client = TestClient(app)

        r_create = client.post(
            "/api/sessions",
            files={"image": ("c.png", _png_bytes(), "image/png")},
            data={"problem": "LED off"},
        )
        sid = r_create.json()["session_id"]
        client.post(
            f"/api/sessions/{sid}/confirm",
            json={"circuit_model": r_create.json()["circuit_model"]},
        )

        # Follow-up limit is 0, so follow-up AI is blocked, but measurement & verdict succeed!
        r_obs = client.post(
            f"/api/sessions/{sid}/observations",
            json={"test_id": "T1", "measured_value": 9.0, "unit": "V"},
        )
        self.assertEqual(r_obs.status_code, 200)
        body = r_obs.json()
        self.assertEqual(body["verdict"]["verdict"], "MATCH")
        self.assertIn("follow-up AI request limit", body["ai_followup_error"])

    def test_bounded_429_retry_respects_retry_after_and_records_usage(self):
        tracker = AIUsageTracker(max_daily_requests=25, max_user_daily_requests=25)

        def call_for_test_identity(*args, **kwargs):
            with scoped_usage_user("bounded-retry-test-user"):
                return call_with_bounded_retry(*args, **kwargs)

        class _RateLimitExc(Exception):
            def __init__(self, headers):
                self.status_code = 429
                self.response = SimpleNamespace(status_code=429, headers=headers)

        # 1. Numeric Retry-After within permitted cap (dict headers) -> sleeps exact interval & retries
        sleeps: list[float] = []
        calls = {"n": 0}

        def _flaky_then_ok():
            calls["n"] += 1
            if calls["n"] == 1:
                raise _RateLimitExc({"Retry-After": "1.25"})
            return SimpleNamespace(
                usage=SimpleNamespace(prompt_tokens=42, completion_tokens=18)
            )

        res = call_for_test_identity(
            _flaky_then_ok,
            provider="gemini",
            model_id="gemini-3.8-flash",
            tracker=tracker,
            max_retries=1,
            max_retry_delay_seconds=2.0,
            sleep_fn=sleeps.append,
        )
        self.assertIsNotNone(res)
        self.assertEqual(sleeps, [1.25])
        records = tracker.get_records()
        self.assertEqual(len(records), 2)
        self.assertTrue(records[0].rate_limited)
        self.assertEqual(records[0].http_status, 429)
        self.assertEqual(records[1].http_status, 200)
        self.assertEqual(records[1].input_tokens, 42)
        self.assertEqual(records[1].output_tokens, 18)

        # 2. Numeric Retry-After with httpx.Headers exceeding cap -> NO retry, immediate AIRateLimitError
        sleeps_exceeded: list[float] = []
        calls_exceeded = {"n": 0}

        def _exceeds_cap():
            calls_exceeded["n"] += 1
            raise _RateLimitExc(httpx.Headers({"Retry-After": "10.0"}))

        with self.assertRaises(AIRateLimitError):
            call_for_test_identity(
                _exceeds_cap,
                provider="groq",
                model_id="qwen/qwen3.8-27b",
                tracker=tracker,
                max_retries=1,
                max_retry_delay_seconds=2.0,
                sleep_fn=sleeps_exceeded.append,
            )
        self.assertEqual(calls_exceeded["n"], 1)
        self.assertEqual(sleeps_exceeded, [])

        # 3. Numeric Retry-After with httpx.Headers within cap -> sleeps exact interval & retries
        sleeps_httpx: list[float] = []
        calls_httpx = {"n": 0}

        def _httpx_within_cap():
            calls_httpx["n"] += 1
            if calls_httpx["n"] == 1:
                raise _RateLimitExc(httpx.Headers({"retry-after": "0.75"}))
            return SimpleNamespace()

        call_for_test_identity(
            _httpx_within_cap,
            provider="gemini",
            model_id="gemini-3.8-flash",
            tracker=tracker,
            max_retries=1,
            max_retry_delay_seconds=2.0,
            sleep_fn=sleeps_httpx.append,
        )
        self.assertEqual(sleeps_httpx, [0.75])

        # 4. HTTP-date Retry-After within cap
        fixed_now = datetime(2026, 11, 28, 12, 0, 0, tzinfo=timezone.utc)
        target_dt = datetime(2026, 11, 28, 12, 0, 1, tzinfo=timezone.utc)
        http_date = format_datetime(target_dt, usegmt=True)
        sleeps_date: list[float] = []
        calls_date = {"n": 0}

        def _date_within_cap():
            calls_date["n"] += 1
            if calls_date["n"] == 1:
                raise _RateLimitExc({"Retry-After": http_date})
            return SimpleNamespace()

        call_for_test_identity(
            _date_within_cap,
            provider="gemini",
            model_id="gemini-3.8-flash",
            tracker=tracker,
            max_retries=1,
            max_retry_delay_seconds=2.0,
            sleep_fn=sleeps_date.append,
            now_fn=lambda: fixed_now,
        )
        self.assertEqual(sleeps_date, [1.0])

        # 5. Missing Retry-After -> bounded retry using default 0.5s cap
        sleeps_missing: list[float] = []
        calls_missing = {"n": 0}

        def _missing_header():
            calls_missing["n"] += 1
            raise _RateLimitExc({})

        with self.assertRaises(AIRateLimitError):
            call_for_test_identity(
                _missing_header,
                provider="groq",
                model_id="qwen/qwen3.8-27b",
                tracker=tracker,
                max_retries=1,
                max_retry_delay_seconds=2.0,
                sleep_fn=sleeps_missing.append,
            )
        self.assertEqual(calls_missing["n"], 2)
        self.assertEqual(sleeps_missing, [0.5])

        # 6. Invalid Retry-After -> handled safely without crashing, uses bounded retry
        sleeps_invalid: list[float] = []
        calls_invalid = {"n": 0}

        def _invalid_header():
            calls_invalid["n"] += 1
            if calls_invalid["n"] == 1:
                raise _RateLimitExc({"Retry-After": "not-valid-or-negative"})
            return SimpleNamespace()

        call_for_test_identity(
            _invalid_header,
            provider="gemini",
            model_id="gemini-3.8-flash",
            tracker=tracker,
            max_retries=1,
            max_retry_delay_seconds=2.0,
            sleep_fn=sleeps_invalid.append,
        )
        self.assertEqual(sleeps_invalid, [0.5])

    def test_pre_call_quota_reservation_persistence_failures_and_concurrency(self):
        from app.models.api import ObservationRequest
        from app.models.observation import MeasurementUnit
        from app.services.gemini_service import GeminiServiceError
        from app.services.session_service import SessionService
        from app.services.session_store import SessionConflictError

        store = InMemorySessionStore()

        class _CheckingPerc:
            def __init__(self, fail: bool = False):
                self.calls = 0
                self.fail = fail
                self.seen_count_in_store = None

            def perceive_circuit(self, raw_image_bytes: bytes, problem_description: str):
                self.calls += 1
                assert len(store._items) == 1
                sid = next(iter(store._items))
                self.seen_count_in_store = store.get(sid).ai_request_count
                if self.fail:
                    raise GeminiServiceError("Perception provider failed")
                return _StubPerc().perceive_circuit(raw_image_bytes, problem_description)

        class _NoopDiag:
            def generate_initial_diagnosis(self, **kwargs):
                raise AssertionError("Should not be called")

        # 1. Initial perception failure still keeps session identifiable & consumes quota=1
        perc_fail = _CheckingPerc(fail=True)
        svc_fail_perc = SessionService(
            settings=Settings(max_daily_ai_requests=30, max_ai_requests_per_session=5),
            store=store,
            gemini_service=perc_fail,
            diagnostic_service=_NoopDiag(),
        )
        with self.assertRaises(GeminiServiceError):
            svc_fail_perc.create_session(
                raw_image_bytes=_png_bytes(),
                problem="LED off",
                owner_id="free-tier-test-owner",
            )
        self.assertEqual(perc_fail.seen_count_in_store, 1)
        self.assertEqual(len(store._items), 1)
        failed_sid = next(iter(store._items))
        self.assertEqual(store.get(failed_sid).ai_request_count, 1)

        # 2. Fresh store: create (1) -> confirm (2) -> failed followup (3, followup=1)
        store2 = InMemorySessionStore()

        class _StoreRefPerc:
            def __init__(self):
                self.calls = 0
                self.seen_count_in_store = None

            def perceive_circuit(self, raw_image_bytes: bytes, problem_description: str):
                self.calls += 1
                sid = next(iter(store2._items))
                self.seen_count_in_store = store2.get(sid).ai_request_count
                return _StubPerc().perceive_circuit(raw_image_bytes, problem_description)

        class _StoreRefDiag:
            def __init__(self):
                self.init_calls = 0
                self.followup_calls = 0
                self.seen_init_count = None
                self.seen_followup_counts = None

            def generate_initial_diagnosis(self, *, problem_description: str, confirmed_circuit: CircuitModel):
                self.init_calls += 1
                sid = next(iter(store2._items))
                self.seen_init_count = store2.get(sid).ai_request_count
                return _StubDiag().generate_initial_diagnosis(
                    problem_description=problem_description,
                    confirmed_circuit=confirmed_circuit,
                )

            def generate_followup_diagnosis(self, **kwargs):
                self.followup_calls += 1
                sid = next(iter(store2._items))
                s = store2.get(sid)
                self.seen_followup_counts = (s.ai_request_count, s.ai_followup_count)
                raise GeminiServiceError("Follow-up failed")

        perc2 = _StoreRefPerc()
        diag2 = _StoreRefDiag()
        svc2 = SessionService(
            settings=Settings(
                max_daily_ai_requests=30,
                max_ai_requests_per_session=3,
                max_followup_ai_requests_per_session=2,
            ),
            store=store2,
            gemini_service=perc2,
            diagnostic_service=diag2,
        )
        created = svc2.create_session(
            raw_image_bytes=_png_bytes(),
            problem="LED off",
            owner_id="free-tier-test-owner",
        )
        sid = created.session_id
        self.assertEqual(perc2.seen_count_in_store, 1)
        self.assertEqual(store2.get(sid).ai_request_count, 1)

        svc2.confirm_session(
            session_id=sid,
            client_circuit_model=created.circuit_model,
            owner_id="free-tier-test-owner",
        )
        self.assertEqual(diag2.seen_init_count, 2)
        self.assertEqual(store2.get(sid).ai_request_count, 2)

        # Follow-up fails, but reservation (3, followup=1) AND verdict are persisted
        obs_res = svc2.submit_observation(
            session_id=sid,
            req=ObservationRequest(test_id="T1", measured_value=9.0, unit=MeasurementUnit.V),
            owner_id="free-tier-test-owner",
        )
        self.assertEqual(obs_res.verdict.verdict.value, "MATCH")
        self.assertIsNotNone(obs_res.ai_followup_error)
        self.assertEqual(diag2.seen_followup_counts, (3, 1))
        self.assertEqual(store2.get(sid).ai_request_count, 3)

        # 3. Total session quota (3) blocks next provider call (0 new calls)
        s_mod = store2.get(sid)
        s_mod.tests[0].completed = False
        store2.update(s_mod, expected_version=s_mod.version)
        prev_fu_calls = diag2.followup_calls
        obs_blocked = svc2.submit_observation(
            session_id=sid,
            req=ObservationRequest(test_id="T1", measured_value=9.0, unit=MeasurementUnit.V),
            owner_id="free-tier-test-owner",
        )
        self.assertEqual(diag2.followup_calls, prev_fu_calls)
        self.assertIn("Session AI request limit", obs_blocked.ai_followup_error or "")

        # 4. Concurrent reservation with stale version raises SessionConflictError
        stale_session = store2.get(sid)
        fresh_session = store2.get(sid)
        fresh_session.problem_description = "Concurrent update"
        store2.update(fresh_session, expected_version=fresh_session.version)

        svc_conc = SessionService(
            settings=Settings(max_daily_ai_requests=30, max_ai_requests_per_session=10),
            store=store2,
            gemini_service=perc2,
            diagnostic_service=diag2,
        )
        with self.assertRaises(SessionConflictError):
            svc_conc._reserve_session_ai_quota(stale_session, is_followup=False)

    def test_firestore_daily_tracker_atomic_rollover_concurrency_and_fail_closed(self):
        import threading
        from unittest.mock import patch
        from app.services.ai_usage import (
            AIUsageStoreUnavailableError,
            FirestoreDailyUsageTracker,
            create_usage_tracker,
        )
        from app.services.groq_service import GroqService

        # Mock Firestore client with lock-protected transactional get/set
        class _FakeSnap:
            def __init__(self, data):
                self._data = data
                self.exists = data is not None

            def to_dict(self):
                return dict(self._data) if self._data is not None else None

        class _FakeDocRef:
            def __init__(self, col_dict, doc_id):
                self._col = col_dict
                self._id = doc_id

            def get(self, transaction=None):
                return _FakeSnap(self._col.get(self._id))

        class _FakeTransaction:
            _read_only = False
            _max_attempts = 5
            _id = b"fake-tx"

            def __init__(self, lock):
                self._lock = lock
                self._writes = []

            def _begin(self, retry_id=None):
                self._lock.acquire()

            def _clean_up(self):
                if self._lock.locked():
                    self._lock.release()

            def _commit(self):
                for doc_ref, data in self._writes:
                    doc_ref._col[doc_ref._id] = dict(data)
                self._writes.clear()
                return []

            def _rollback(self):
                self._writes.clear()

            def set(self, doc_ref, data):
                self._writes.append((doc_ref, data))

        class _FakeFirestore:
            def __init__(self):
                self.collections = {}
                self._lock = threading.Lock()

            def collection(self, name):
                col = self.collections.setdefault(name, {})
                return SimpleNamespace(document=lambda doc_id: _FakeDocRef(col, doc_id))

            def transaction(self):
                return _FakeTransaction(self._lock)

        fake_fs = _FakeFirestore()
        current_dt = [datetime(2026, 11, 28, 23, 59, 0, tzinfo=timezone.utc)]
        tracker = FirestoreDailyUsageTracker(
            collection_name="ai_usage_daily",
            max_daily_requests=2,
            client=fake_fs,
            now_fn=lambda: current_dt[0],
        )

        # 1. Missing daily doc starts at 0 -> increments to 1
        self.assertEqual(tracker.reserve_daily_slot(user_id="quota-test-user"), 1)
        doc_day1 = fake_fs.collections["ai_usage_daily"]["2026-11-28"]
        self.assertEqual(doc_day1["count"], 1)
        self.assertEqual(set(doc_day1.keys()), {"count", "updated_at", "schema_version"})

        # 2. Second reservation reaches cap (2)
        self.assertEqual(tracker.reserve_daily_slot(user_id="quota-test-user"), 2)

        # 3. Third reservation at limit is rejected
        with self.assertRaises(AIQuotaExceededError):
            tracker.reserve_daily_slot(user_id="quota-test-user")

        # 4. UTC date rollover uses separate daily document
        current_dt[0] = datetime(2026, 11, 29, 0, 0, 5, tzinfo=timezone.utc)
        self.assertEqual(tracker.reserve_daily_slot(user_id="quota-test-user"), 1)
        self.assertEqual(fake_fs.collections["ai_usage_daily"]["2026-11-29"]["count"], 1)

        # 5. Concurrent reservations cannot exceed limit
        fake_fs_conc = _FakeFirestore()
        conc_tracker = FirestoreDailyUsageTracker(
            collection_name="ai_usage_daily",
            max_daily_requests=3,
            client=fake_fs_conc,
        )
        results = []
        errors = []

        def _worker():
            try:
                results.append(conc_tracker.reserve_daily_slot(user_id="quota-test-user"))
            except AIQuotaExceededError as exc:
                errors.append(exc)

        threads = [threading.Thread(target=_worker) for _ in range(6)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(sorted(results), [1, 2, 3])
        self.assertEqual(len(errors), 3)

        # 6. Retry reserves another slot & is blocked when daily budget exhausted
        retry_tracker = AIUsageTracker(max_daily_requests=1)
        calls = {"n": 0}

        class _Exc429(Exception):
            status_code = 429

        def _always_429():
            calls["n"] += 1
            raise _Exc429("429")

        # Attempt 1 uses slot 1; retry attempt 2 is blocked by AIQuotaExceededError (never calls _always_429 again)
        with scoped_usage_user("retry-quota-test-user"):
            with self.assertRaises(AIQuotaExceededError):
                call_with_bounded_retry(
                    _always_429,
                    provider="gemini",
                    model_id="gemini-3.8-flash",
                    tracker=retry_tracker,
                    max_retries=1,
                    sleep_fn=lambda _: None,
                )
        self.assertEqual(calls["n"], 1)

        # 7. Groq outbound call reserves 1 daily slot (no double count) & failed call still consumes slot
        groq_tracker = AIUsageTracker(max_daily_requests=2)
        groq_svc = GroqService(
            settings=Settings(ai_provider="groq", groq_api_key="test-groq"),
            client_factory=lambda k, t: SimpleNamespace(
                chat=SimpleNamespace(
                    completions=SimpleNamespace(
                        create=lambda **kw: (_ for _ in ()).throw(RuntimeError("500 error"))
                    )
                )
            ),
            usage_tracker=groq_tracker,
        )
        with scoped_usage_user("groq-quota-test-user"):
            with self.assertRaises(Exception):
                groq_svc.perceive_circuit(_png_bytes(), "LED off")
        self.assertEqual(groq_tracker.daily_count, 1)

        # 8. Firestore transaction failure fails closed (HTTP 503) and never falls back to memory
        class _BrokenFS:
            def collection(self, name):
                raise RuntimeError("Firestore outage")

        broken_tracker = FirestoreDailyUsageTracker(
            collection_name="ai_usage_daily",
            max_daily_requests=30,
            client=_BrokenFS(),
        )
        with self.assertRaises(AIUsageStoreUnavailableError):
            broken_tracker.reserve_daily_slot(user_id="quota-test-user")

        with patch("google.cloud.firestore.Client", side_effect=RuntimeError("No ADC")):
            with self.assertRaises(AIUsageStoreUnavailableError):
                create_usage_tracker(Settings(session_store="firestore"))

    def test_groq_sdk_max_retries_zero_with_mock_transport(self):
        import groq

        http_calls = []

        def _handler(request: httpx.Request) -> httpx.Response:
            http_calls.append(request.url)
            return httpx.Response(503, json={"error": {"message": "Service unavailable"}})

        hc = httpx.Client(transport=httpx.MockTransport(_handler))
        client = groq.Groq(api_key="dummy", timeout=5.0, max_retries=0, http_client=hc)
        self.assertEqual(client.max_retries, 0)
        with self.assertRaises(groq.InternalServerError):
            client.chat.completions.create(
                model="qwen/qwen3.8-27b",
                messages=[{"role": "user", "content": "hi"}],
            )
        # Exactly ONE HTTP request occurred (no hidden SDK retries)
        self.assertEqual(len(http_calls), 1)

    def test_gemini_sdk_retry_disabled_with_mock_transport(self):
        import httpx2
        import google.genai as genai
        from google.genai import types

        # 1. 503 response -> exactly 1 outbound HTTP request
        calls_503 = []

        def _handler_503(request: httpx2.Request) -> httpx2.Response:
            calls_503.append(request.url)
            return httpx2.Response(503, json={"error": {"message": "Service unavailable"}})

        hc_503 = httpx2.Client(transport=httpx2.MockTransport(_handler_503))
        client_503 = genai.Client(
            api_key="dummy",
            http_options=types.HttpOptions(
                timeout=5000,
                api_version="v1beta",
                retry_options=types.HttpRetryOptions(attempts=0),
                httpx_client=hc_503,
            ),
        )
        self.assertEqual(client_503.interactions.sdk_configuration.retry_config.max_retries, 0)
        with self.assertRaises(Exception):
            client_503.interactions.create(model="gemini-3.8-flash", input="hi")
        self.assertEqual(len(calls_503), 1)

        # 2. Connection failure -> exactly 1 outbound HTTP request
        calls_conn = []

        def _handler_conn(request: httpx2.Request) -> httpx2.Response:
            calls_conn.append(request.url)
            raise httpx2.ConnectError("Connection refused", request=request)

        hc_conn = httpx2.Client(transport=httpx2.MockTransport(_handler_conn))
        client_conn = genai.Client(
            api_key="dummy",
            http_options=types.HttpOptions(
                timeout=5000,
                api_version="v1beta",
                retry_options=types.HttpRetryOptions(attempts=0),
                httpx_client=hc_conn,
            ),
        )
        with self.assertRaises(Exception):
            client_conn.interactions.create(model="gemini-3.8-flash", input="hi")
        self.assertEqual(len(calls_conn), 1)

        # 3. Circuit Doc retry wrapper reserves 1 slot per HTTP attempt & blocks when exhausted
        calls_429 = []

        def _handler_429(request: httpx2.Request) -> httpx2.Response:
            calls_429.append(request.url)
            return httpx2.Response(
                429,
                headers={"Retry-After": "0.1"},
                json={"error": {"message": "Rate limited"}},
            )

        hc_429 = httpx2.Client(transport=httpx2.MockTransport(_handler_429))
        client_429 = genai.Client(
            api_key="dummy",
            http_options=types.HttpOptions(
                timeout=5000,
                api_version="v1beta",
                retry_options=types.HttpRetryOptions(attempts=0),
                httpx_client=hc_429,
            ),
        )
        tracker = AIUsageTracker(max_daily_requests=2)
        with scoped_usage_user("gemini-sdk-retry-test-user"):
            with self.assertRaises(AIRateLimitError):
                call_with_bounded_retry(
                    lambda: client_429.interactions.create(model="gemini-3.8-flash", input="hi"),
                    provider="gemini",
                    model_id="gemini-3.8-flash",
                    tracker=tracker,
                    max_retries=1,
                    max_retry_delay_seconds=1.0,
                    sleep_fn=lambda _: None,
                )
        # 1 initial attempt + 1 Circuit Doc retry = 2 HTTP calls, 2 daily slots
        self.assertEqual(len(calls_429), 2)
        self.assertEqual(tracker.daily_count, 2)

        # Next attempt is blocked before HTTP transmission
        with scoped_usage_user("gemini-sdk-retry-test-user"):
            with self.assertRaises(AIQuotaExceededError):
                call_with_bounded_retry(
                    lambda: client_429.interactions.create(model="gemini-3.8-flash", input="hi"),
                    provider="gemini",
                    model_id="gemini-3.8-flash",
                    tracker=tracker,
                    max_retries=1,
                    sleep_fn=lambda _: None,
                )
        self.assertEqual(len(calls_429), 2)

    def test_http_503_bounded_recovery_accounting_and_session_preservation(self):
        import json
        import httpx2
        import google.genai as genai
        from google.genai import types
        from app.services.ai_usage import AIProviderUnavailableError
        from app.services.diagnostic_service import DiagnosticService
        from app.services.gemini_service import GeminiService

        valid_perc_payload = {
            "id": "int_1",
            "status": "completed",
            "model": "gemini-3.8-flash",
            "steps": [
                {
                    "type": "model_output",
                    "content": [
                        {
                            "type": "text",
                            "text": json.dumps({
                                "components": [
                                    {
                                        "component_id": "U1",
                                        "component_type": "IC",
                                        "visible_label": "NE555",
                                        "interpreted_value": None,
                                        "unit": None,
                                        "confidence": 0.9,
                                        "evidence": "8-pin DIP",
                                        "classification": "OBSERVED",
                                    }
                                ],
                                "connections": [],
                                "topology": {
                                    "proposed_type": "NE555 astable",
                                    "confidence": 0.85,
                                    "supporting_evidence": "Timer IC",
                                    "alternative_interpretations": [],
                                },
                                "missing_information": [],
                                "overall_confidence": 0.85,
                                "overall_confidence_explanation": "Clear",
                            }),
                        }
                    ],
                }
            ],
        }

        # 1. First 503, second attempt succeeds -> 2 HTTP calls, 2 daily slots
        calls_recover = []

        def _handler_recover(req: httpx2.Request) -> httpx2.Response:
            calls_recover.append(req.url)
            if len(calls_recover) == 1:
                return httpx2.Response(503, json={"error": {"message": "high demand"}})
            return httpx2.Response(200, json=valid_perc_payload)

        hc_rec = httpx2.Client(transport=httpx2.MockTransport(_handler_recover))
        c_rec = genai.Client(
            api_key="dummy",
            http_options=types.HttpOptions(
                timeout=5000,
                api_version="v1beta",
                retry_options=types.HttpRetryOptions(attempts=0),
                httpx_client=hc_rec,
            ),
        )
        tracker_rec = AIUsageTracker(max_daily_requests=5)
        sleeps_rec = []
        with scoped_usage_user("http-recovery-test-user"):
            res_rec = call_with_bounded_retry(
                lambda: c_rec.interactions.create(model="gemini-3.8-flash", input="hi"),
                provider="gemini",
                model_id="gemini-3.8-flash",
                tracker=tracker_rec,
                max_retries=1,
                max_retry_delay_seconds=2.0,
                sleep_fn=sleeps_rec.append,
                jitter_fn=lambda a, b: 0.1,
            )
        self.assertEqual(res_rec.status, "completed")
        self.assertEqual(len(calls_recover), 2)
        self.assertEqual(tracker_rec.daily_count, 2)
        self.assertEqual(sleeps_rec, [0.6])  # 0.5 + 0.1 jitter
        self.assertEqual([r.http_status for r in tracker_rec.get_records()], [503, 200])

        # 2. Two consecutive 503 responses -> 2 HTTP calls, AIProviderUnavailableError, HTTP 503 at API
        calls_two_503 = []

        def _handler_two_503(req: httpx2.Request) -> httpx2.Response:
            calls_two_503.append(req.url)
            return httpx2.Response(503, json={"error": {"message": "overloaded"}})

        hc_two = httpx2.Client(transport=httpx2.MockTransport(_handler_two_503))
        c_two = genai.Client(
            api_key="dummy",
            http_options=types.HttpOptions(
                timeout=5000,
                api_version="v1beta",
                retry_options=types.HttpRetryOptions(attempts=0),
                httpx_client=hc_two,
            ),
        )
        tracker_two = AIUsageTracker(max_daily_requests=5)
        cfg_two = Settings(
            ai_provider="gemini",
            gemini_api_key="dummy-key",
            groq_api_key="should-not-switch",
            max_ai_retries=1,
            max_retry_delay_seconds=2.0,
        )
        gem_two = GeminiService(
            settings=cfg_two,
            client_factory=lambda k, t: c_two,
            usage_tracker=tracker_two,
        )
        app_two = create_app(
            settings=cfg_two,
            store=InMemorySessionStore(),
            gemini_service=gem_two,
            diagnostic_service=_StubDiag(),
        )
        app_two.state.session_service._usage_tracker = tracker_two
        client_api = TestClient(app_two)
        r_503 = client_api.post(
            "/api/sessions",
            files={"image": ("c.png", _png_bytes(), "image/png")},
            data={"problem": "LED off"},
        )
        self.assertEqual(r_503.status_code, 503)
        self.assertIn("temporarily unavailable", r_503.json()["detail"])
        self.assertEqual(len(calls_two_503), 2)
        self.assertEqual(tracker_two.daily_count, 2)

        # 3. Daily quota exhausted before 503 retry -> 1 HTTP call, AIQuotaExceededError
        calls_quota = []

        def _handler_q(req: httpx2.Request) -> httpx2.Response:
            calls_quota.append(req.url)
            return httpx2.Response(503, json={"error": {"message": "overloaded"}})

        hc_q = httpx2.Client(transport=httpx2.MockTransport(_handler_q))
        c_q = genai.Client(
            api_key="dummy",
            http_options=types.HttpOptions(
                timeout=5000,
                api_version="v1beta",
                retry_options=types.HttpRetryOptions(attempts=0),
                httpx_client=hc_q,
            ),
        )
        tracker_q = AIUsageTracker(max_daily_requests=1)
        with scoped_usage_user("http-retry-quota-test-user"):
            with self.assertRaises(AIQuotaExceededError):
                call_with_bounded_retry(
                    lambda: c_q.interactions.create(model="gemini-3.8-flash", input="hi"),
                    provider="gemini",
                    model_id="gemini-3.8-flash",
                    tracker=tracker_q,
                    max_retries=1,
                    sleep_fn=lambda _: None,
                )
        self.assertEqual(len(calls_quota), 1)
        self.assertEqual(len(tracker_q.get_records()), 1)  # prevented retry not counted

        # 4. Retry-After on 503 (numeric, HTTP-date, exceeding cap) + non-retryable 400
        class _Exc503(Exception):
            def __init__(self, headers):
                self.status_code = 503
                self.response = SimpleNamespace(status_code=503, headers=headers)

        sleeps_num = []
        n_calls = {"n": 0}

        def _503_num():
            n_calls["n"] += 1
            if n_calls["n"] == 1:
                raise _Exc503({"Retry-After": "1.5"})
            return SimpleNamespace()

        call_with_bounded_retry(
            _503_num,
            provider="gemini",
            model_id="gemini-3.8-flash",
            max_retries=1,
            max_retry_delay_seconds=2.0,
            sleep_fn=sleeps_num.append,
        )
        self.assertEqual(sleeps_num, [1.5])

        fixed_now = datetime(2026, 11, 28, 12, 0, 0, tzinfo=timezone.utc)
        http_date = format_datetime(datetime(2026, 11, 28, 12, 0, 1, tzinfo=timezone.utc), usegmt=True)
        sleeps_dt = []
        dt_calls = {"n": 0}

        def _503_dt():
            dt_calls["n"] += 1
            if dt_calls["n"] == 1:
                raise _Exc503({"Retry-After": http_date})
            return SimpleNamespace()

        call_with_bounded_retry(
            _503_dt,
            provider="gemini",
            model_id="gemini-3.8-flash",
            max_retries=1,
            max_retry_delay_seconds=2.0,
            sleep_fn=sleeps_dt.append,
            now_fn=lambda: fixed_now,
        )
        self.assertEqual(sleeps_dt, [1.0])

        # Exceeding cap -> fails immediately without retrying
        cap_calls = {"n": 0}
        with self.assertRaises(AIProviderUnavailableError):
            call_with_bounded_retry(
                lambda: (cap_calls.__setitem__("n", cap_calls["n"] + 1), (_ for _ in ()).throw(_Exc503({"Retry-After": "15"}))),
                provider="gemini",
                model_id="gemini-3.8-flash",
                max_retries=1,
                max_retry_delay_seconds=2.0,
                sleep_fn=lambda _: (_ for _ in ()).throw(AssertionError("Must not sleep")),
            )
        self.assertEqual(cap_calls["n"], 1)

        # Non-retryable 400 -> 1 attempt only
        bad_calls = {"n": 0}

        class _Exc400(Exception):
            status_code = 400

        with self.assertRaises(_Exc400):
            call_with_bounded_retry(
                lambda: (bad_calls.__setitem__("n", bad_calls["n"] + 1), (_ for _ in ()).throw(_Exc400("bad"))),
                provider="gemini",
                model_id="gemini-3.8-flash",
                max_retries=1,
                sleep_fn=lambda _: None,
            )
        self.assertEqual(bad_calls["n"], 1)

        # 5. Session preservation when follow-up diagnosis hits 503
        store_obs = InMemorySessionStore()
        tracker_obs = AIUsageTracker(max_daily_requests=10)
        diag_obs = DiagnosticService(
            settings=Settings(ai_provider="gemini", gemini_api_key="dummy", max_ai_retries=1),
            client_factory=lambda k, t: c_two,
            usage_tracker=tracker_obs,
        )
        # Stub initial diagnosis once, then let follow-up hit 503 via real DiagnosticService
        orig_init = diag_obs.generate_initial_diagnosis
        diag_obs.generate_initial_diagnosis = _StubDiag().generate_initial_diagnosis

        app_obs = create_app(
            settings=Settings(ai_provider="gemini", gemini_api_key="dummy"),
            store=store_obs,
            gemini_service=_StubPerc(),
            diagnostic_service=diag_obs,
        )
        c_obs = TestClient(app_obs)
        r_cr = c_obs.post(
            "/api/sessions",
            files={"image": ("c.png", _png_bytes(), "image/png")},
            data={"problem": "LED off"},
        )
        sid = r_cr.json()["session_id"]
        c_obs.post(f"/api/sessions/{sid}/confirm", json={"circuit_model": r_cr.json()["circuit_model"]})
        r_fu = c_obs.post(
            f"/api/sessions/{sid}/observations",
            json={"test_id": "T1", "measured_value": 9.0, "unit": "V"},
        )
        self.assertEqual(r_fu.status_code, 200)
        body = r_fu.json()
        self.assertEqual(body["verdict"]["verdict"], "MATCH")
        self.assertNotEqual(body["status"], "Resolved")
        self.assertEqual(body["hypotheses"][0]["status"], "open")
        self.assertIn("temporarily unavailable", body["ai_followup_error"])


if __name__ == "__main__":
    unittest.main()
