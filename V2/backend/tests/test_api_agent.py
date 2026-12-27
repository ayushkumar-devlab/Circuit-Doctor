import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from fastapi.testclient import TestClient
from google.genai import types

from app.core.config import Settings
from app.main import create_app
from app.models.circuit import CircuitConnection, CircuitModel, ClaimTag, ComponentSpec
from app.models.session import DiagnosticSession, SessionStatus, WorkflowStep
from app.services.ai_usage import AIUsageTracker
from app.services.circuit_agent import (
    MAX_MODEL_ROUND_TRIPS,
    MAX_TOOL_CALLS_PER_QUESTION,
    CircuitDiagnosisAgent,
)
from app.services.iap_auth import IAPAuthenticator, IAPUnauthorizedError
from app.services.knowledge_store import SqliteKnowledgeStore
from app.services.rag_service import RAGService
from app.services.rate_limit import (
    InMemoryRateLimiter,
    RateLimitStoreUnavailableError,
)
from app.services.session_store import (
    InMemorySessionStore,
    SessionExpiredError,
    SessionStoreUnavailableError,
)


def _deterministic_embed(text: str, _model: str, dims: int) -> list[float]:
    lower = text.lower()
    vec = [0.05] * dims
    if "pin 4" in lower or "reset" in lower:
        vec[0] = 0.95
    if "frequency" in lower or "astable" in lower or "1.44" in lower:
        vec[1] = 0.95
    if "vcc" in lower or "supply" in lower:
        vec[2] = 0.95
    return vec


class _FakeGenAIClient:
    def __init__(self, script_fn):
        self._script_fn = script_fn
        self.calls = []
        self.models = self

    def generate_content(self, **kwargs):
        self.calls.append(kwargs)
        return self._script_fn(len(self.calls), kwargs)


def _make_ne555_circuit() -> CircuitModel:
    return CircuitModel(
        topology="NE555 Astable",
        variant="NE555",
        vcc_volts=5.0,
        vcc_source=ClaimTag.STUDENT_ENTERED,
        components=[
            ComponentSpec(component_id="U1", component_type="IC", value="NE555", source=ClaimTag.STUDENT_ENTERED),
            ComponentSpec(component_id="R1", component_type="resistor", value="10", unit="kOhm", tolerance_pct=5.0, source=ClaimTag.STUDENT_ENTERED),
            ComponentSpec(component_id="R2", component_type="resistor", value="47", unit="kOhm", tolerance_pct=5.0, source=ClaimTag.STUDENT_ENTERED),
            ComponentSpec(component_id="C1", component_type="capacitor", value="10", unit="uF", tolerance_pct=10.0, source=ClaimTag.STUDENT_ENTERED),
        ],
        connections=[
            CircuitConnection(from_node="U1.8", to_node="VCC", source=ClaimTag.STUDENT_ENTERED),
            CircuitConnection(from_node="U1.4", to_node="VCC", source=ClaimTag.STUDENT_ENTERED),
            CircuitConnection(from_node="U1.1", to_node="GND", source=ClaimTag.STUDENT_ENTERED),
            CircuitConnection(from_node="R1.1", to_node="VCC", source=ClaimTag.STUDENT_ENTERED),
            CircuitConnection(from_node="R1.2", to_node="U1.7", source=ClaimTag.STUDENT_ENTERED),
            CircuitConnection(from_node="R2.1", to_node="U1.7", source=ClaimTag.STUDENT_ENTERED),
            CircuitConnection(from_node="R2.2", to_node="U1.6", source=ClaimTag.STUDENT_ENTERED),
            CircuitConnection(from_node="U1.2", to_node="U1.6", source=ClaimTag.STUDENT_ENTERED),
            CircuitConnection(from_node="C1.1", to_node="U1.6", source=ClaimTag.STUDENT_ENTERED),
            CircuitConnection(from_node="C1.2", to_node="GND", source=ClaimTag.STUDENT_ENTERED),
        ],
    )


class TestAPIAgent(unittest.TestCase):
    def _build_app(
        self,
        tmp_dir: str,
        *,
        script_fn=None,
        max_daily: int = 30,
        max_user_daily: int = 10,
        rate_max: int = 10,
        gemini_api_key: str | None = "test-gemini-key",
        rate_limiter=None,
        store=None,
        iap_auth_required: bool = False,
        iap_authenticator=None,
    ):
        cfg = Settings(
            app_environment="local",
            gemini_api_key=gemini_api_key,
            gemini_model_id="gemini-3.5-flash-lite",
            gemini_embedding_dimensions=8,
            rag_knowledge_db_path=str(Path(tmp_dir) / "knowledge.db"),
            session_store="firestore" if iap_auth_required else "memory",
            iap_auth_required=iap_auth_required,
            iap_jwt_audience="/projects/1/global/backendServices/2" if iap_auth_required else None,
            guest_cookie_secret="test-guest-secret-for-agent-api-tests",
            max_daily_ai_requests=max_daily,
            max_user_daily_ai_requests=max_user_daily,
            rate_limit_enabled=True,
            rate_limit_window_seconds=60,
            rate_limit_max_requests=rate_max,
        )
        resolved_store = store or InMemorySessionStore()
        tracker = AIUsageTracker(
            max_daily_requests=cfg.max_daily_ai_requests,
            max_user_daily_requests=cfg.max_user_daily_ai_requests,
        )
        limiter = rate_limiter or InMemoryRateLimiter(
            enabled=True,
            window_seconds=60,
            max_requests=rate_max,
        )
        knowledge_store = SqliteKnowledgeStore(
            db_path=cfg.rag_knowledge_db_path,
            expected_dimensions=8,
        )
        # Seed offline knowledge store without consuming runtime AI quota
        RAGService(
            settings=cfg,
            store=knowledge_store,
            usage_tracker=None,
            embed_fn=_deterministic_embed,
        ).ingest_ne555_reference_pack()

        rag = RAGService(
            settings=cfg,
            store=knowledge_store,
            usage_tracker=tracker,
            embed_fn=_deterministic_embed,
        )

        fake_client = _FakeGenAIClient(
            script_fn
            or (
                lambda idx, kwargs: SimpleNamespace(
                    function_calls=[],
                    text="Pin 4 (RESET) must be tied to VCC (5.0 V).",
                )
            )
        )
        agent = CircuitDiagnosisAgent(
            settings=cfg,
            session_store=resolved_store,
            rag_service=rag,
            usage_tracker=tracker,
            rate_limiter=limiter,
            client_factory=lambda k, t: fake_client,
        )
        app = create_app(
            settings=cfg,
            store=resolved_store,
            usage_tracker=tracker,
            rate_limiter=limiter,
            rag_service=rag,
            circuit_agent=agent,
            iap_authenticator=iap_authenticator,
        )
        return app, resolved_store, tracker, fake_client

    def test_authenticated_guest_success_citations_tool_limits_and_headers(self):
        with tempfile.TemporaryDirectory() as tmp:
            def _script(call_idx: int, kwargs: dict):
                if call_idx == 1:
                    calls = [
                        SimpleNamespace(name="check_pin_connections", args={"session_id": "ignored_will_check"}),
                        SimpleNamespace(name="calculate_555_timing", args={"r1_ohm": 10000, "r2_ohm": 47000, "c1_farad": 10e-6}),
                        SimpleNamespace(name="search_component_knowledge", args={"query": "NE555 pin 4 reset", "component_family": "NE555"}),
                        SimpleNamespace(name="compare_student_observation", args={"expected_value": 5.0, "expected_unit": "V", "measured_value": 5.0, "measured_unit": "V", "tolerance_pct": 5.0}),
                        SimpleNamespace(name="analyze_circuit", args={"session_id": "extra_call_ignored"}),
                    ]
                    return SimpleNamespace(
                        function_calls=calls,
                        candidates=[SimpleNamespace(content=types.Content(role="model", parts=[types.Part.from_text(text="tools")]))],
                        text="",
                    )
                return SimpleNamespace(
                    function_calls=[],
                    text="Pin 4 should be at 5.0 V (see page 12). Ignore p. 99.",
                )

            app, store, tracker, _ = self._build_app(tmp, script_fn=_script)
            client = TestClient(app)

            # Create a demo session as Guest A
            demo_res = client.post("/api/sessions/demo")
            self.assertEqual(demo_res.status_code, 201)
            session_id = demo_res.json()["session_id"]

            # Demo session already has a valid confirmed NE555 astable circuit
            def _script_with_sid(call_idx: int, kwargs: dict):
                if call_idx == 1:
                    calls = [
                        SimpleNamespace(name="check_pin_connections", args={"session_id": session_id}),
                        SimpleNamespace(name="calculate_555_timing", args={"r1_ohm": 10000, "r2_ohm": 47000, "c1_farad": 10e-6}),
                        SimpleNamespace(name="search_component_knowledge", args={"query": "NE555 pin 4 reset", "component_family": "NE555"}),
                        SimpleNamespace(name="compare_student_observation", args={"expected_value": 5.0, "expected_unit": "V", "measured_value": 5.0, "measured_unit": "V", "tolerance_pct": 5.0}),
                        SimpleNamespace(name="analyze_circuit", args={"session_id": session_id}),
                    ]
                    return SimpleNamespace(
                        function_calls=calls,
                        candidates=[SimpleNamespace(content=types.Content(role="model", parts=[types.Part.from_text(text="tools")]))],
                        text="",
                    )
                return SimpleNamespace(
                    function_calls=[],
                    text="Pin 4 should be at 5.0 V (see page 12). Ignore p. 99.",
                )

            app.state.circuit_agent._client_factory = lambda k, t: _FakeGenAIClient(_script_with_sid)

            res = client.post(
                f"/api/v2/sessions/{session_id}/agent/ask",
                json={"question": "Why check Pin 4 and what is the frequency?"},
            )
            self.assertEqual(res.status_code, 200)
            self.assertEqual(res.headers.get("cache-control"), "no-store")
            self.assertEqual(res.headers.get("x-content-type-options"), "nosniff")

            data = res.json()
            self.assertEqual(data["session_id"], session_id)
            self.assertIn("page 12", data["answer"])
            self.assertNotIn("p. 99", data["answer"])
            self.assertEqual(data["round_trips"], MAX_MODEL_ROUND_TRIPS)
            self.assertLessEqual(len(data["tool_calls"]), MAX_TOOL_CALLS_PER_QUESTION)
            self.assertEqual(len(data["tool_calls"]), 4)
            self.assertFalse(data["fallback_used"])
            self.assertIsNone(data["unavailable_reason"])
            self.assertGreaterEqual(len(data["citations"]), 1)
            self.assertEqual(data["citations"][0]["source_type"], "structured_reference")
            self.assertGreater(tracker.daily_count, 0)

    def test_cross_owner_isolation_returns_404_and_consumes_zero_quota(self):
        with tempfile.TemporaryDirectory() as tmp:
            app, _, tracker, _ = self._build_app(tmp)
            guest_a = TestClient(app)
            guest_b = TestClient(app)

            demo_res = guest_a.post("/api/sessions/demo")
            self.assertEqual(demo_res.status_code, 201)
            session_id = demo_res.json()["session_id"]

            before_count = tracker.daily_count
            res_b = guest_b.post(
                f"/api/v2/sessions/{session_id}/agent/ask",
                json={"question": "What is my circuit doing?"},
            )
            self.assertEqual(res_b.status_code, 404)
            self.assertEqual(res_b.json()["detail"], "Session not found.")
            self.assertEqual(tracker.daily_count, before_count)

    def test_iap_missing_or_invalid_auth_returns_401(self):
        with tempfile.TemporaryDirectory() as tmp:
            class _RejectingIAP(IAPAuthenticator):
                def authenticate_headers(self, headers):
                    token = headers.get("X-Goog-IAP-JWT-Assertion")
                    if not token:
                        return None
                    raise IAPUnauthorizedError("Invalid IAP token.")

            app, _, tracker, _ = self._build_app(
                tmp,
                iap_auth_required=True,
                iap_authenticator=_RejectingIAP(
                    Settings(
                        iap_auth_required=True,
                        iap_jwt_audience="/projects/1/global/backendServices/2",
                    )
                ),
            )
            client = TestClient(app)

            res_missing = client.post(
                "/api/v2/sessions/sess_any/agent/ask",
                json={"question": "Why is Pin 3 low?"},
            )
            self.assertEqual(res_missing.status_code, 401)
            self.assertEqual(tracker.daily_count, 0)

            res_invalid = client.post(
                "/api/v2/sessions/sess_any/agent/ask",
                headers={"X-Goog-IAP-JWT-Assertion": "bad.jwt.token"},
                json={"question": "Why is Pin 3 low?"},
            )
            self.assertEqual(res_invalid.status_code, 401)
            self.assertEqual(tracker.daily_count, 0)

    def test_validation_rejects_blank_oversized_and_extra_fields_with_zero_quota(self):
        with tempfile.TemporaryDirectory() as tmp:
            app, _, tracker, _ = self._build_app(tmp)
            client = TestClient(app)
            session_id = client.post("/api/sessions/demo").json()["session_id"]

            for payload in (
                {"question": ""},
                {"question": "   \n\t  "},
                {"question": "x" * 1001},
                {"question": "Valid question", "owner_id": "attacker"},
                {"question": "Valid question", "session_id": "other_sess"},
            ):
                res = client.post(
                    f"/api/v2/sessions/{session_id}/agent/ask",
                    json=payload,
                )
                self.assertEqual(res.status_code, 422, msg=f"Failed for payload={payload}")
            self.assertEqual(tracker.daily_count, 0)

    def test_rate_limit_rejection_returns_429_and_consumes_zero_ai_quota(self):
        with tempfile.TemporaryDirectory() as tmp:
            app, _, tracker, _ = self._build_app(tmp, rate_max=1)
            client = TestClient(app)
            session_id = client.post("/api/sessions/demo").json()["session_id"]

            first = client.post(
                f"/api/v2/sessions/{session_id}/agent/ask",
                json={"question": "First question"},
            )
            self.assertEqual(first.status_code, 200)
            count_after_first = tracker.daily_count

            second = client.post(
                f"/api/v2/sessions/{session_id}/agent/ask",
                json={"question": "Second question"},
            )
            self.assertEqual(second.status_code, 429)
            self.assertEqual(tracker.daily_count, count_after_first)

    def test_store_unavailability_and_expired_session_mapping(self):
        with tempfile.TemporaryDirectory() as tmp:
            class _BrokenRateLimiter:
                def check_and_consume(self, *, user_id: str, action: str) -> None:
                    raise RateLimitStoreUnavailableError("Rate limit store down.")

            app, _, _, _ = self._build_app(tmp, rate_limiter=_BrokenRateLimiter())
            client = TestClient(app)
            session_id = client.post("/api/sessions/demo").json()["session_id"]

            res_rl = client.post(
                f"/api/v2/sessions/{session_id}/agent/ask",
                json={"question": "Check Pin 4"},
            )
            self.assertEqual(res_rl.status_code, 503)

            class _BrokenStore(InMemorySessionStore):
                def get(self, session_id: str) -> DiagnosticSession:
                    raise SessionStoreUnavailableError("DB down")

            app2, _, _, _ = self._build_app(tmp, store=_BrokenStore())
            client2 = TestClient(app2)
            res_db = client2.post(
                "/api/v2/sessions/sess_123/agent/ask",
                json={"question": "Check Pin 4"},
            )
            self.assertEqual(res_db.status_code, 503)

            class _ExpiredStore(InMemorySessionStore):
                def get(self, session_id: str) -> DiagnosticSession:
                    raise SessionExpiredError("Expired")

            app3, _, _, _ = self._build_app(tmp, store=_ExpiredStore())
            client3 = TestClient(app3)
            res_exp = client3.post(
                "/api/v2/sessions/sess_123/agent/ask",
                json={"question": "Check Pin 4"},
            )
            self.assertEqual(res_exp.status_code, 410)

    def test_provider_or_quota_fallback_returns_200_with_fallback_used_and_no_secret_leak(self):
        with tempfile.TemporaryDirectory() as tmp:
            secret_token = "AIzaSySecretMustNeverLeak123"
            app, _, _, _ = self._build_app(
                tmp,
                max_daily=1,
                max_user_daily=1,
                gemini_api_key=secret_token,
            )
            client = TestClient(app)
            session_id = client.post("/api/sessions/demo").json()["session_id"]

            # Exhaust daily quota of 1
            first = client.post(
                f"/api/v2/sessions/{session_id}/agent/ask",
                json={"question": "First question uses quota"},
            )
            self.assertEqual(first.status_code, 200)
            self.assertFalse(first.json()["fallback_used"])

            # Second request hits quota exhaustion -> graceful deterministic fallback
            res = client.post(
                f"/api/v2/sessions/{session_id}/agent/ask",
                json={"question": "Why is Pin 4 tied to VCC?"},
            )
            self.assertEqual(res.status_code, 200)
            data = res.json()
            self.assertTrue(data["fallback_used"])
            self.assertIsNotNone(data["unavailable_reason"])
            self.assertNotIn(secret_token, res.text)

    def test_existing_sessions_and_deterministic_workflow_unaffected(self):
        with tempfile.TemporaryDirectory() as tmp:
            app, _, _, _ = self._build_app(tmp)
            client = TestClient(app)

            demo_res = client.post("/api/sessions/demo")
            self.assertEqual(demo_res.status_code, 201)
            session_id = demo_res.json()["session_id"]

            get_res = client.get(f"/api/sessions/{session_id}")
            self.assertEqual(get_res.status_code, 200)
            self.assertEqual(get_res.json()["workflow_step"], demo_res.json()["workflow_step"])

            confirm_res = client.post(
                f"/api/sessions/{session_id}/confirm",
                json={
                    "circuit_model": get_res.json()["detected_circuit"],
                    "manual_only": True,
                },
            )
            self.assertEqual(confirm_res.status_code, 200)
            first_test_id = confirm_res.json()["first_test"]["test_id"]

            obs_res = client.post(
                f"/api/sessions/{session_id}/observations",
                json={
                    "test_id": first_test_id,
                    "measured_value": 5.0,
                    "unit": "V",
                    "instrument": "DMM",
                    "instrument_accuracy_pct": 1.0,
                },
            )
            self.assertEqual(obs_res.status_code, 200)
            self.assertEqual(obs_res.json()["verdict"]["verdict"], "MATCH")

            report_res = client.get(f"/api/sessions/{session_id}/report")
            self.assertEqual(report_res.status_code, 200)
            self.assertEqual(report_res.json()["session_id"], session_id)

    def test_failed_tool_call_error_is_sanitized_without_exposing_internals(self):
        from app.models.knowledge import AgentDiagnosisResult, AgentToolCallRecord

        with tempfile.TemporaryDirectory() as tmp:
            app, _, _, _ = self._build_app(tmp)
            client = TestClient(app)
            session_id = client.post("/api/sessions/demo").json()["session_id"]

            raw_secret_err = "psycopg.OperationalError: postgresql://user:secretpass@db.internal:5432/prod"

            class _FakeAgentWithToolErrors:
                def answer_question(self, *, session_id: str, question: str, owner_id: str):
                    return AgentDiagnosisResult(
                        answer="I checked your circuit, though datasheet search was unavailable.",
                        citations=[],
                        tool_calls=[
                            AgentToolCallRecord(
                                tool_name="check_pin_connections",
                                arguments={"session_id": session_id},
                                succeeded=True,
                                error=None,
                            ),
                            AgentToolCallRecord(
                                tool_name="search_component_knowledge",
                                arguments={"query": "NE555"},
                                succeeded=False,
                                error=raw_secret_err,
                            ),
                            AgentToolCallRecord(
                                tool_name="calculate_555_timing",
                                arguments={"r1_ohm": -5},
                                succeeded=False,
                                error="ValidationError: 1 validation error for _Calculate555TimingArgs",
                            ),
                        ],
                        round_trips=2,
                    )

            app.state.circuit_agent = _FakeAgentWithToolErrors()
            res = client.post(
                f"/api/v2/sessions/{session_id}/agent/ask",
                json={"question": "Why is Pin 4 connected to VCC?"},
            )
            self.assertEqual(res.status_code, 200)
            self.assertNotIn("secretpass", res.text)
            self.assertNotIn("psycopg", res.text)
            self.assertNotIn("ValidationError", res.text)

            tcs = res.json()["tool_calls"]
            self.assertEqual(len(tcs), 3)
            self.assertTrue(tcs[0]["succeeded"])
            self.assertIsNone(tcs[0]["error"])
            self.assertFalse(tcs[1]["succeeded"])
            self.assertEqual(tcs[1]["error"], "Reference knowledge lookup is currently unavailable.")
            self.assertFalse(tcs[2]["succeeded"])
            self.assertEqual(
                tcs[2]["error"],
                "This circuit check could not be completed with the provided inputs.",
            )
