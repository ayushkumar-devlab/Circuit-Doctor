import io
import json
import unittest
from pathlib import Path
from types import SimpleNamespace

from fastapi.testclient import TestClient
from PIL import Image

from app.core.config import Settings
from app.main import create_app
from app.models.circuit import CircuitConnection, CircuitModel, ClaimTag, ComponentSpec
from app.models.hypothesis import Hypothesis, HypothesisStatus, HypothesisUpdateProposal
from app.models.perception import CircuitPerceptionResponse, TopologyAssessment
from app.models.session import TestStep
from app.services.ai_usage import AIUsageStoreUnavailableError
from app.services.gemini_service import (
    CircuitPerceptionResult,
    GeminiService,
    GeminiServiceError,
)
from app.services.session_store import InMemorySessionStore


def _png_bytes() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (24, 24), color=(15, 80, 40)).save(buf, format="PNG")
    return buf.getvalue()


def _mock_gemini_perception() -> dict:
    return {
        "components": [
            {
                "component_id": "U1",
                "component_type": "IC",
                "visible_label": "Unknown timer IC",
                "interpreted_value": None,
                "unit": None,
                "confidence": 0.95,
                "evidence": "Eight-pin integrated circuit package.",
                "classification": "OBSERVED",
            },
            {
                "component_id": "R1",
                "component_type": "resistor",
                "visible_label": None,
                "interpreted_value": 10.0,
                "unit": "kOhm",
                "confidence": 0.8,
                "evidence": "Resistor label is readable.",
                "classification": "OBSERVED",
            },
        ],
        "connections": [],
        "topology": {
            "proposed_type": "Generic oscillator",
            "confidence": 0.8,
            "supporting_evidence": "Timer IC and timing resistor are visible.",
            "alternative_interpretations": [],
        },
        "missing_information": ["Capacitor value is not visible."],
        "overall_confidence": 0.8,
        "overall_confidence_explanation": "The circuit family is not confirmed.",
    }


def _test_settings() -> Settings:
    return Settings(
        gemini_api_key="test-key",
        gemini_model_id="gemini-3.8-flash",
        gemini_max_output_tokens=2048,
        gemini_timeout_seconds=15.0,
        max_image_bytes=1024 * 1024,
        session_store="memory",
        firestore_collection="test",
        session_ttl_seconds=3600,
        cors_origins=("http://localhost:5173",),
        enable_api_docs=True,
        max_problem_length=2000,
        max_specs_bytes=16384,
        max_session_doc_bytes=900000,
    )


class _StubGeminiService:
    def __init__(self, fail: bool = False):
        self.fail = fail
        self.call_count = 0

    def perceive_circuit(self, raw_image_bytes: bytes, problem_description: str):
        self.call_count += 1
        if self.fail:
            raise GeminiServiceError("Gemini perception unavailable")
        model = CircuitModel(
            topology="NE555 astable",
            variant="NE555",
            vcc_volts=9.0,
            components=[
                ComponentSpec(name="U1", kind="IC", confidence=0.9, tag=ClaimTag.OBSERVED),
                ComponentSpec(
                    name="RA", kind="resistor", value=1.0, unit="kOhm",
                    tolerance_pct=5.0, confidence=0.8, tag=ClaimTag.OBSERVED
                ),
                ComponentSpec(
                    name="RB", kind="resistor", value=10.0, unit="kOhm",
                    tolerance_pct=5.0, confidence=0.8, tag=ClaimTag.OBSERVED
                ),
                ComponentSpec(
                    name="C", kind="capacitor", value=10.0, unit="uF",
                    tolerance_pct=10.0, confidence=0.8, tag=ClaimTag.OBSERVED
                ),
                ComponentSpec(
                    name="C2", kind="capacitor", value=10.0, unit="nF",
                    tolerance_pct=10.0, confidence=0.8, tag=ClaimTag.OBSERVED
                ),
            ],
            connections=[
                CircuitConnection(from_node="U1.pin_8", to_node="VCC", tag=ClaimTag.OBSERVED),
                CircuitConnection(from_node="U1.pin_4", to_node="VCC", tag=ClaimTag.OBSERVED),
                CircuitConnection(from_node="U1.pin_1", to_node="GND", tag=ClaimTag.OBSERVED),
                CircuitConnection(from_node="RA.terminal_1", to_node="VCC", tag=ClaimTag.OBSERVED),
                CircuitConnection(from_node="RA.terminal_2", to_node="U1.pin_7", tag=ClaimTag.OBSERVED),
                CircuitConnection(from_node="U1.pin_2", to_node="U1.pin_6", tag=ClaimTag.OBSERVED),
                CircuitConnection(from_node="RB.terminal_1", to_node="U1.pin_7", tag=ClaimTag.OBSERVED),
                CircuitConnection(from_node="RB.terminal_2", to_node="U1.pin_6", tag=ClaimTag.OBSERVED),
                CircuitConnection(from_node="C.pos", to_node="U1.pin_6", tag=ClaimTag.OBSERVED),
                CircuitConnection(from_node="C.neg", to_node="GND", tag=ClaimTag.OBSERVED),
                CircuitConnection(from_node="U1.pin_5", to_node="C2.terminal_1", tag=ClaimTag.OBSERVED),
                CircuitConnection(from_node="C2.terminal_2", to_node="GND", tag=ClaimTag.OBSERVED),
            ],
            missing_info=["Pin 4 connection obscured"],
            confirmed_by_student=False,
        )
        perception = CircuitPerceptionResponse(
            topology=TopologyAssessment(
                proposed_type="NE555 astable",
                confidence=0.8,
                supporting_evidence="8-pin timer with RC network",
            ),
            overall_confidence=0.8,
            overall_confidence_explanation="Clear layout.",
        )
        return CircuitPerceptionResult(
            perception=perception, circuit_model=model, model_id="gemini-3.8-flash"
        )


class _StubDiagnosticService:
    def __init__(self, fail_followup: bool = False, unknown_expected: bool = False):
        self.fail_followup = fail_followup
        self.unknown_expected = unknown_expected

    def generate_initial_diagnosis(self, *, problem_description: str, confirmed_circuit: CircuitModel):
        hyps = [
            Hypothesis(
                id="H1",
                title="Pin 4 RESET pulled low",
                evidence_summary="Pin 4 jumper unclear",
                tag=ClaimTag.ASSUMED,
                status=HypothesisStatus.OPEN,
            )
        ]
        if self.unknown_expected:
            t1 = TestStep(
                test_id="T1",
                objective="Check unknown node",
                instrument="Multimeter",
                test_point="Node A",
                procedure=["Probe Node A"],
                expected_result_text="Unknown",
                safety="Check polarity.",
                investigates_hypothesis_ids=["H1"],
            )
        else:
            t1 = TestStep(
                test_id="T1",
                objective="Check Pin 4 voltage",
                instrument="Multimeter",
                test_point="Pin 4 to GND",
                procedure=["Probe Pin 4"],
                expected_result_text="9.0 V",
                expected_numeric=9.0,
                expected_unit="V",
                tolerance_pct=5.0,
                tolerance_justification="Supply tolerance ±5%",
                safety="Check polarity.",
                investigates_hypothesis_ids=["H1"],
            )
        return hyps, t1, "Start with T1."

    def generate_followup_diagnosis(self, **kwargs):
        if self.fail_followup:
            raise GeminiServiceError("Follow-up AI failed")
        updates = [
            HypothesisUpdateProposal(
                hypothesis_id="H1",
                proposed_status=HypothesisStatus.ELIMINATED,
                reason="Pin 4 measured 9.0 V",
            )
        ]
        t2 = TestStep(
            test_id="T2",
            objective="Measure output frequency",
            instrument="Oscilloscope",
            test_point="Pin 3 to GND",
            procedure=["Probe Pin 3"],
            expected_result_text="6.87 Hz",
            expected_numeric=6.87,
            expected_unit="Hz",
            tolerance_pct=15.0,
            tolerance_justification="RC component tolerance",
            safety="Use 10x probe.",
            investigates_hypothesis_ids=["H1"],
        )
        return updates, t2, "Proceed to frequency verification."


class TestAPISessions(unittest.TestCase):
    def _make_client(self, *, fail_perc=False, fail_followup=False, unknown_expected=False, max_bytes=1024 * 1024):
        cfg = _test_settings()
        cfg = Settings(**{**cfg.__dict__, "max_image_bytes": max_bytes})
        self._last_store = InMemorySessionStore(ttl_seconds=3600)
        self._last_gemini = _StubGeminiService(fail=fail_perc)
        app = create_app(
            settings=cfg,
            store=self._last_store,
            gemini_service=self._last_gemini,
            diagnostic_service=_StubDiagnosticService(
                fail_followup=fail_followup, unknown_expected=unknown_expected
            ),
        )
        return TestClient(app)

    def test_health_and_security_headers(self):
        client = self._make_client()
        r = client.get("/health")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["status"], "ok")
        self.assertEqual(r.headers.get("X-Content-Type-Options"), "nosniff")
        self.assertEqual(r.headers.get("X-Frame-Options"), "DENY")

    def test_create_session_validation_and_failures(self):
        client = self._make_client(max_bytes=50)
        r_big = client.post(
            "/api/sessions",
            files={"image": ("c.png", _png_bytes(), "image/png")},
            data={"problem": "Not blinking"},
        )
        self.assertEqual(r_big.status_code, 413)
        self.assertEqual(r_big.json()["error"], "HTTP_413")
        self.assertIn("detail", r_big.json())
        self.assertEqual(self._last_gemini.call_count, 0)
        self.assertEqual(len(self._last_store._items), 0)

        client2 = self._make_client()
        r_missing = client2.post(
            "/api/sessions",
            data={"problem": "Not blinking"},
        )
        self.assertEqual(r_missing.status_code, 422)
        self.assertEqual(r_missing.json()["error"], "HTTP_422")
        self.assertIn("detail", r_missing.json())
        self.assertNotIn("Traceback", str(r_missing.json()))

        r_bad_img = client2.post(
            "/api/sessions",
            files={"image": ("c.png", b"not-an-image", "image/png")},
            data={"problem": "Not blinking"},
        )
        self.assertEqual(r_bad_img.status_code, 400)
        self.assertEqual(r_bad_img.json()["error"], "HTTP_400")
        self.assertIn("detail", r_bad_img.json())
        self.assertEqual(self._last_gemini.call_count, 0)
        self.assertEqual(len(self._last_store._items), 0)

        bmp_buf = io.BytesIO()
        Image.new("RGB", (16, 16), color=(0, 0, 0)).save(bmp_buf, format="BMP")
        r_bmp = client2.post(
            "/api/sessions",
            files={"image": ("c.bmp", bmp_buf.getvalue(), "image/bmp")},
            data={"problem": "Not blinking"},
        )
        self.assertEqual(r_bmp.status_code, 400)
        self.assertEqual(r_bmp.json()["error"], "HTTP_400")
        self.assertEqual(self._last_gemini.call_count, 0)
        self.assertEqual(len(self._last_store._items), 0)

        r_empty_prob = client2.post(
            "/api/sessions",
            files={"image": ("c.png", _png_bytes(), "image/png")},
            data={"problem": "   "},
        )
        self.assertEqual(r_empty_prob.status_code, 400)
        self.assertEqual(self._last_gemini.call_count, 0)
        self.assertEqual(len(self._last_store._items), 0)

        client_fail = self._make_client(fail_perc=True)
        r_fail = client_fail.post(
            "/api/sessions",
            files={"image": ("c.png", _png_bytes(), "image/png")},
            data={"problem": "Not blinking"},
        )
        self.assertEqual(r_fail.status_code, 502)
        self.assertEqual(self._last_gemini.call_count, 1)
        # Session and initial AI quota reservation are persisted before provider call
        self.assertEqual(len(self._last_store._items), 1)

    def test_mocked_gemini_image_workflow_retries_and_generates_report(self):
        class _SequenceInteractions:
            def __init__(self):
                self.responses = [
                    _UpstreamError("Temporary outage", 503),
                    _mock_gemini_perception(),
                ]
                self.calls = []

            def create(self, **kwargs):
                self.calls.append(kwargs)
                response = self.responses.pop(0)
                if isinstance(response, Exception):
                    raise response
                return SimpleNamespace(output_text=json.dumps(response))

        class _UpstreamError(RuntimeError):
            status_code = 503
            headers = {"Retry-After": "30"}

        interaction = _SequenceInteractions()
        cfg = _test_settings()
        store = InMemorySessionStore(ttl_seconds=3600)
        gemini = GeminiService(
            settings=cfg,
            client_factory=lambda _key, _timeout: SimpleNamespace(
                interactions=interaction
            ),
        )
        app = create_app(
            settings=cfg,
            store=store,
            gemini_service=gemini,
            diagnostic_service=_StubDiagnosticService(),
        )
        client = TestClient(app)
        problem = "Oscillator output is not switching"
        specs = '{"vcc_volts":9.0,"bench":"Lab A"}'

        failed = client.post(
            "/api/sessions",
            files={"image": ("c.png", _png_bytes(), "image/png")},
            data={"problem": problem, "specs": specs},
        )
        self.assertEqual(failed.status_code, 503)
        session_id = failed.json()["session_id"]
        before_retry = store.get(session_id)
        self.assertEqual(before_retry.perception_state, "failed")
        self.assertEqual(before_retry.problem_description, problem)
        self.assertEqual(json.loads(before_retry.specs_json or "{}"), json.loads(specs))
        created_at = before_retry.created_at
        self.assertEqual(len(store._items), 1)

        invalid_retry = client.post(
            f"/api/sessions/{session_id}/retry-perception",
            files={"image": ("bad.png", b"corrupted", "image/png")},
        )
        self.assertEqual(invalid_retry.status_code, 400)
        self.assertEqual(store.get(session_id).perception_state, "failed")
        self.assertEqual(len(interaction.calls), 1)

        retried = client.post(
            f"/api/sessions/{session_id}/retry-perception",
            files={"image": ("c.png", _png_bytes(), "image/png")},
        )
        self.assertEqual(retried.status_code, 200)
        self.assertEqual(retried.json()["session_id"], session_id)
        self.assertEqual(len(store._items), 1)
        saved = store.get(session_id)
        self.assertEqual(saved.perception_state, "completed")
        self.assertEqual(saved.problem_description, problem)
        self.assertEqual(json.loads(saved.specs_json or "{}"), json.loads(specs))
        self.assertEqual(saved.created_at, created_at)
        self.assertEqual(saved.detected_circuit.components[1].value, 10.0)
        self.assertFalse(saved.detected_circuit.confirmed_by_student)
        self.assertEqual(len(interaction.calls), 2)
        self.assertEqual(
            interaction.calls[0]["input"][1]["mime_type"],
            "image/png",
        )
        self.assertEqual(
            interaction.calls[0]["input"][0]["text"],
            interaction.calls[1]["input"][0]["text"],
        )

        confirmed = client.post(
            f"/api/sessions/{session_id}/confirm",
            json={"circuit_model": retried.json()["circuit_model"]},
        )
        self.assertEqual(confirmed.status_code, 200)
        self.assertTrue(confirmed.json()["circuit_model"]["confirmed_by_student"])

        first_observation = client.post(
            f"/api/sessions/{session_id}/observations",
            json={"test_id": "T1", "measured_value": 9.0, "unit": "V"},
        )
        self.assertEqual(first_observation.status_code, 200)
        second_observation = client.post(
            f"/api/sessions/{session_id}/observations",
            json={"test_id": "T2", "measured_value": 6.9, "unit": "Hz"},
        )
        self.assertEqual(second_observation.status_code, 200)
        self.assertEqual(second_observation.json()["status"], "Resolved")

        report = client.get(f"/api/sessions/{session_id}/report")
        self.assertEqual(report.status_code, 200)
        self.assertTrue(report.json()["verified"])
        self.assertEqual(report.json()["circuit_source"], "ai_perceived")
        self.assertEqual(len(report.json()["measurements"]), 2)

    def test_mocked_gemini_provider_errors_are_safe_and_recoverable(self):
        class _UpstreamError(RuntimeError):
            def __init__(self, message: str, status_code: int):
                super().__init__(message)
                self.status_code = status_code
                self.headers = {"Retry-After": "30"}

        scenarios = [
            (TimeoutError("mock timeout"), 504),
            (_UpstreamError("rate limited", 429), 429),
            (_UpstreamError("server unavailable", 503), 503),
            (RuntimeError("provider echoed AIzaFakeSecretKey12345"), 502),
        ]
        for error, expected_status in scenarios:
            with self.subTest(expected_status=expected_status):
                cfg = _test_settings()
                store = InMemorySessionStore(ttl_seconds=3600)

                class _FailingInteractions:
                    def create(self, **_kwargs):
                        raise error

                gemini = GeminiService(
                    settings=cfg,
                    client_factory=lambda _key, _timeout: SimpleNamespace(
                        interactions=_FailingInteractions()
                    ),
                )
                app = create_app(
                    settings=cfg,
                    store=store,
                    gemini_service=gemini,
                    diagnostic_service=_StubDiagnosticService(),
                )
                response = TestClient(app).post(
                    "/api/sessions",
                    files={"image": ("c.png", _png_bytes(), "image/png")},
                    data={"problem": "Output is not switching"},
                )

                self.assertEqual(response.status_code, expected_status)
                body = response.json()
                self.assertEqual(body["error"], f"HTTP_{expected_status}")
                self.assertTrue(body["session_id"])
                self.assertNotIn("AIzaFakeSecretKey12345", response.text)
                self.assertNotIn("Traceback", response.text)
                saved = store.get(body["session_id"])
                self.assertEqual(saved.perception_state, "failed")
                self.assertEqual(saved.problem_description, "Output is not switching")

    def test_incomplete_gemini_response_is_safe_and_recoverable(self):
        incomplete = _mock_gemini_perception()
        del incomplete["topology"]
        incomplete["provider_echo"] = "AIzaFakeSecretKey12345"
        cfg = _test_settings()
        store = InMemorySessionStore(ttl_seconds=3600)

        class _InvalidResponseInteractions:
            def create(self, **_kwargs):
                return SimpleNamespace(output_text=json.dumps(incomplete))

        gemini = GeminiService(
            settings=cfg,
            client_factory=lambda _key, _timeout: SimpleNamespace(
                interactions=_InvalidResponseInteractions()
            ),
        )
        app = create_app(
            settings=cfg,
            store=store,
            gemini_service=gemini,
            diagnostic_service=_StubDiagnosticService(),
        )
        response = TestClient(app).post(
            "/api/sessions",
            files={"image": ("c.png", _png_bytes(), "image/png")},
            data={"problem": "Output is not switching"},
        )

        self.assertEqual(response.status_code, 502)
        self.assertEqual(response.json()["error"], "HTTP_502")
        self.assertTrue(response.json()["session_id"])
        self.assertNotIn("AIzaFakeSecretKey12345", response.text)
        self.assertNotIn("Traceback", response.text)
        self.assertEqual(
            store.get(response.json()["session_id"]).perception_state,
            "failed",
        )

    def test_manual_circuit_cannot_be_overwritten_by_perception_retry(self):
        client = self._make_client(fail_perc=True)
        created = client.post(
            "/api/sessions",
            files={"image": ("c.png", _png_bytes(), "image/png")},
            data={"problem": "Circuit output is not switching"},
        )
        self.assertEqual(created.status_code, 502)
        session_id = created.json()["session_id"]

        manual = client.post(
            f"/api/sessions/{session_id}/manual-circuit",
            json={
                "circuit_model": {
                    "topology": "Student-entered test circuit",
                    "variant": "Unknown",
                    "components": [
                        {"name": "U1", "kind": "IC", "tag": "STUDENT_ENTERED"}
                    ],
                    "connections": [],
                }
            },
        )
        self.assertEqual(manual.status_code, 200)
        manual_model = self._last_store.get(session_id).detected_circuit.model_dump()

        self._last_gemini.fail = False
        retry = client.post(
            f"/api/sessions/{session_id}/retry-perception",
            files={"image": ("c.png", _png_bytes(), "image/png")},
        )

        self.assertEqual(retry.status_code, 409)
        self.assertEqual(self._last_gemini.call_count, 1)
        saved = self._last_store.get(session_id)
        self.assertEqual(saved.perception_state, "manual")
        self.assertEqual(saved.circuit_source, "student_manual")
        self.assertEqual(saved.detected_circuit.model_dump(), manual_model)

    def test_usage_store_failure_marks_perception_retryable(self):
        class _FailingUsageTracker:
            def reserve_daily_slot(self, user_id=None):
                raise AIUsageStoreUnavailableError("private usage-store detail")

            def record_usage(self, **_kwargs):
                return None

        cfg = _test_settings()
        store = InMemorySessionStore(ttl_seconds=3600)
        tracker = _FailingUsageTracker()

        class _NeverCalledInteractions:
            def create(self, **_kwargs):
                raise AssertionError("Gemini must not be called when quota reservation fails")

        gemini = GeminiService(
            settings=cfg,
            usage_tracker=tracker,
            client_factory=lambda _key, _timeout: SimpleNamespace(
                interactions=_NeverCalledInteractions()
            ),
        )
        app = create_app(
            settings=cfg,
            store=store,
            gemini_service=gemini,
            diagnostic_service=_StubDiagnosticService(),
            usage_tracker=tracker,
        )
        response = TestClient(app).post(
            "/api/sessions",
            files={"image": ("c.png", _png_bytes(), "image/png")},
            data={"problem": "Output is not switching"},
        )

        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()["error"], "HTTP_503")
        self.assertTrue(response.json()["session_id"])
        self.assertNotIn("private usage-store detail", response.text)
        saved = store.get(response.json()["session_id"])
        self.assertEqual(saved.perception_state, "failed")
        self.assertEqual(saved.problem_description, "Output is not switching")

    def test_full_workflow_confirm_observations_and_report(self):
        client = self._make_client()

        # 1. Create session
        r_create = client.post(
            "/api/sessions",
            files={"image": ("c.png", _png_bytes(), "image/png")},
            data={"problem": "LED not blinking"},
        )
        self.assertEqual(r_create.status_code, 201)
        data = r_create.json()
        sid = data["session_id"]
        self.assertTrue(data["confirmation_required"])
        self.assertFalse(data["circuit_model"]["confirmed_by_student"])

        # Observation before confirmation rejected
        r_early = client.post(
            f"/api/sessions/{sid}/observations",
            json={"test_id": "T1", "measured_value": 9.0, "unit": "V"},
        )
        self.assertEqual(r_early.status_code, 409)

        # 2. Confirm circuit (even if client sends confirmed_by_student=False, backend sets True)
        r_conf = client.post(
            f"/api/sessions/{sid}/confirm",
            json={"circuit_model": data["circuit_model"]},
        )
        self.assertEqual(r_conf.status_code, 200)
        self.assertTrue(r_conf.json()["circuit_model"]["confirmed_by_student"])
        self.assertEqual(r_conf.json()["first_test"]["test_id"], "T1")

        # Re-confirming already confirmed session rejected
        r_reconf = client.post(
            f"/api/sessions/{sid}/confirm",
            json={"circuit_model": data["circuit_model"]},
        )
        self.assertEqual(r_reconf.status_code, 409)

        # Unknown test_id rejected
        r_unk_test = client.post(
            f"/api/sessions/{sid}/observations",
            json={"test_id": "T_BAD", "measured_value": 9.0, "unit": "V"},
        )
        self.assertEqual(r_unk_test.status_code, 400)

        # 3. Submit T1 observation -> MATCH, Partially verified, T2 issued
        r_obs1 = client.post(
            f"/api/sessions/{sid}/observations",
            json={"test_id": "T1", "measured_value": 9.0, "unit": "V"},
        )
        self.assertEqual(r_obs1.status_code, 200)
        self.assertEqual(r_obs1.json()["verdict"]["verdict"], "MATCH")
        self.assertEqual(r_obs1.json()["status"], "Partially verified")
        self.assertEqual(r_obs1.json()["next_test"]["test_id"], "T2")

        # Duplicate / completed test T1 rejected
        r_dup = client.post(
            f"/api/sessions/{sid}/observations",
            json={"test_id": "T1", "measured_value": 9.0, "unit": "V"},
        )
        self.assertEqual(r_dup.status_code, 409)

        # Report before resolution has verified=False
        r_rep_pre = client.get(f"/api/sessions/{sid}/report")
        self.assertEqual(r_rep_pre.status_code, 200)
        self.assertFalse(r_rep_pre.json()["verified"])

        # 4. Submit T2 (Hz verification) -> MATCH -> Resolved
        r_obs2 = client.post(
            f"/api/sessions/{sid}/observations",
            json={"test_id": "T2", "measured_value": 6.9, "unit": "Hz"},
        )
        self.assertEqual(r_obs2.status_code, 200)
        self.assertEqual(r_obs2.json()["verdict"]["verdict"], "MATCH")
        self.assertEqual(r_obs2.json()["status"], "Resolved")

        # No observations after resolution
        r_after = client.post(
            f"/api/sessions/{sid}/observations",
            json={"test_id": "T2", "measured_value": 6.9, "unit": "Hz"},
        )
        self.assertEqual(r_after.status_code, 409)

        # GET session & GET report
        r_get = client.get(f"/api/sessions/{sid}")
        self.assertEqual(r_get.status_code, 200)
        self.assertEqual(r_get.json()["status"], "Resolved")

        r_rep = client.get(f"/api/sessions/{sid}/report")
        self.assertEqual(r_rep.status_code, 200)
        self.assertTrue(r_rep.json()["verified"])
        self.assertEqual(r_rep.json()["final_status"], "Resolved")

    def test_measurement_preserved_when_followup_ai_fails_and_inconclusive(self):
        client = self._make_client(fail_followup=True, unknown_expected=True)
        r_create = client.post(
            "/api/sessions",
            files={"image": ("c.png", _png_bytes(), "image/png")},
            data={"problem": "Unknown IC issue"},
        )
        sid = r_create.json()["session_id"]
        client.post(
            f"/api/sessions/{sid}/confirm",
            json={"circuit_model": r_create.json()["circuit_model"]},
        )

        r_obs = client.post(
            f"/api/sessions/{sid}/observations",
            json={"test_id": "T1", "measured_value": 3.3, "unit": "V"},
        )
        self.assertEqual(r_obs.status_code, 200)
        body = r_obs.json()
        self.assertEqual(body["verdict"]["verdict"], "INCONCLUSIVE")
        self.assertIsNotNone(body["ai_followup_error"])

        # Verify measurement is persisted despite AI follow-up failure
        r_get = client.get(f"/api/sessions/{sid}")
        self.assertEqual(len(r_get.json()["observations"]), 1)
        self.assertEqual(r_get.json()["observations"][0]["verdict"]["verdict"], "INCONCLUSIVE")

    def test_invalid_session_id_returns_404(self):
        client = self._make_client()
        self.assertEqual(client.get("/api/sessions/sess_nonexistent").status_code, 404)
        self.assertEqual(client.get("/api/sessions/sess_nonexistent/report").status_code, 404)

    def test_mismatch_verdict_and_client_cannot_override_expected_values(self):
        client = self._make_client()
        r_create = client.post(
            "/api/sessions",
            files={"image": ("c.png", _png_bytes(), "image/png")},
            data={"problem": "LED not blinking"},
        )
        sid = r_create.json()["session_id"]
        client.post(
            f"/api/sessions/{sid}/confirm",
            json={"circuit_model": r_create.json()["circuit_model"]},
        )

        # Even if client passes extra expected_value / tolerance_pct fields, server ignores them
        # and uses backend expected=9.0 V ±5% -> measured 0.2 V is MISMATCH
        r_obs = client.post(
            f"/api/sessions/{sid}/observations",
            json={
                "test_id": "T1",
                "measured_value": 0.2,
                "unit": "V",
                "expected_value": 0.2,
                "tolerance_pct": 100.0,
            },
        )
        self.assertEqual(r_obs.status_code, 200)
        body = r_obs.json()
        self.assertEqual(body["verdict"]["verdict"], "MISMATCH")
        self.assertEqual(body["verdict"]["expected_value"], 9.0)
        self.assertNotEqual(body["status"], "Resolved")

    def test_synthetic_fixture_upload_pipeline(self):
        fixture_path = Path(__file__).parent / "fixtures" / "synthetic_circuit.png"
        self.assertTrue(fixture_path.exists())
        client = self._make_client()
        r = client.post(
            "/api/sessions",
            files={"image": ("synthetic_circuit.png", fixture_path.read_bytes(), "image/png")},
            data={"problem": "Synthetic fixture upload pipeline test"},
        )
        self.assertEqual(r.status_code, 201)
        body = r.json()
        self.assertFalse(body["circuit_model"]["confirmed_by_student"])
        self.assertTrue(body["confirmation_required"])

    def test_static_spa_serving_and_api_404_isolation(self):
        import tempfile
        from pathlib import Path as _Path

        with tempfile.TemporaryDirectory() as tmpdir:
            root = _Path(tmpdir)
            (root / "index.html").write_text("<html><body>SPA</body></html>", encoding="utf-8")
            (root / "assets").mkdir()
            (root / "assets" / "app.js").write_text("console.log('ok');", encoding="utf-8")

            cfg = _test_settings()
            cfg = Settings(**{**cfg.__dict__, "static_dir": str(root)})
            app = create_app(
                settings=cfg,
                store=InMemorySessionStore(ttl_seconds=3600),
                gemini_service=_StubGeminiService(),
                diagnostic_service=_StubDiagnosticService(),
            )
            client = TestClient(app)

            self.assertEqual(client.get("/health").status_code, 200)
            r_root = client.get("/")
            self.assertEqual(r_root.status_code, 200)
            self.assertIn("SPA", r_root.text)

            r_spa = client.get("/sessions/sess_12345")
            self.assertEqual(r_spa.status_code, 200)
            self.assertIn("SPA", r_spa.text)

            r_js = client.get("/assets/app.js")
            self.assertEqual(r_js.status_code, 200)
            self.assertIn("console.log", r_js.text)

            # Missing static asset and unknown API route must return 404, not index.html
            self.assertEqual(client.get("/assets/missing.js").status_code, 404)
            self.assertEqual(client.get("/api/nonexistent").status_code, 404)


class TestSessionRecovery(unittest.TestCase):
    def test_confirm_recovery_after_503_reuses_saved_circuit_and_blocks_after_completion(self):
        import json
        from app.services.ai_usage import AIProviderUnavailableError

        class _FlakyDiagStub(_StubDiagnosticService):
            def __init__(self):
                super().__init__()
                self.calls = 0
                self.seen_vcc = []

            def generate_initial_diagnosis(self, *, problem_description: str, confirmed_circuit: CircuitModel):
                self.calls += 1
                self.seen_vcc.append(confirmed_circuit.vcc_volts)
                if self.calls == 1:
                    raise AIProviderUnavailableError("Gemini 503")
                return super().generate_initial_diagnosis(
                    problem_description=problem_description,
                    confirmed_circuit=confirmed_circuit,
                )

        store = InMemorySessionStore(ttl_seconds=3600)
        diag = _FlakyDiagStub()
        app = create_app(
            settings=_test_settings(),
            store=store,
            gemini_service=_StubGeminiService(),
            diagnostic_service=diag,
        )
        client = TestClient(app)

        r_create = client.post(
            "/api/sessions",
            files={"image": ("c.png", _png_bytes(), "image/png")},
            data={"problem": "LED does not blink"},
        )
        self.assertEqual(r_create.status_code, 201)
        sid = r_create.json()["session_id"]
        circuit_payload = r_create.json()["circuit_model"]

        # 1st confirm fails with 503; confirmed_circuit must remain persisted
        r_c1 = client.post(f"/api/sessions/{sid}/confirm", json={"circuit_model": circuit_payload})
        self.assertEqual(r_c1.status_code, 503)
        saved = store.get(sid)
        self.assertIsNotNone(saved.confirmed_circuit)
        self.assertEqual(saved.confirmed_circuit.vcc_volts, 9.0)
        self.assertEqual(saved.initial_diagnosis_state, "failed")
        self.assertEqual(saved.ai_request_count, 2)

        # 2nd confirm with different vcc_volts must reuse the saved 9.0V circuit
        modified_payload = json.loads(json.dumps(circuit_payload))
        modified_payload["vcc_volts"] = 5.0
        r_c2 = client.post(f"/api/sessions/{sid}/confirm", json={"circuit_model": modified_payload})
        self.assertEqual(r_c2.status_code, 200)
        body2 = r_c2.json()
        self.assertEqual(len(body2["hypotheses"]), 1)
        self.assertEqual(body2["first_test"]["test_id"], "T1")
        self.assertEqual(diag.seen_vcc, [9.0, 9.0])

        saved2 = store.get(sid)
        self.assertEqual(saved2.initial_diagnosis_state, "completed")
        self.assertEqual(saved2.ai_request_count, 3)

        # 3rd confirm after completion must return 409
        r_c3 = client.post(f"/api/sessions/{sid}/confirm", json={"circuit_model": circuit_payload})
        self.assertEqual(r_c3.status_code, 409)

    def test_initial_perception_recovery_after_503(self):
        from app.services.ai_usage import AIProviderUnavailableError

        class _FlakyGeminiStub(_StubGeminiService):
            def __init__(self):
                super().__init__()
                self.seen_problems = []

            def perceive_circuit(self, raw_image_bytes: bytes, problem_description: str):
                self.seen_problems.append(problem_description)
                if self.call_count == 0:
                    self.call_count += 1
                    raise AIProviderUnavailableError("Gemini 503")
                return super().perceive_circuit(raw_image_bytes, problem_description)

        store = InMemorySessionStore(ttl_seconds=3600)
        gem = _FlakyGeminiStub()
        app = create_app(
            settings=_test_settings(),
            store=store,
            gemini_service=gem,
            diagnostic_service=_StubDiagnosticService(),
        )
        client = TestClient(app)

        # 1st create_session fails with 503 and exposes session_id safely
        r1 = client.post(
            "/api/sessions",
            files={"image": ("c.png", _png_bytes(), "image/png")},
            data={"problem": "Output stuck low", "specs": '{"vcc_volts": 9.0}'},
        )
        self.assertEqual(r1.status_code, 503)
        body1 = r1.json()
        self.assertEqual(body1["error"], "HTTP_503")
        sid = body1.get("session_id")
        self.assertIsNotNone(sid)
        self.assertNotIn("test-key", str(body1))

        # Session can be fetched via GET
        r_get = client.get(f"/api/sessions/{sid}")
        self.assertEqual(r_get.status_code, 200)
        self.assertEqual(len(store._items), 1)
        self.assertEqual(store.get(sid).perception_state, "failed")

        # Retry perception updates the same session without creating a duplicate
        r_retry = client.post(
            f"/api/sessions/{sid}/retry-perception",
            files={"image": ("c.png", _png_bytes(), "image/png")},
        )
        self.assertEqual(r_retry.status_code, 200)
        retry_body = r_retry.json()
        self.assertEqual(retry_body["session_id"], sid)
        self.assertEqual(len(store._items), 1)
        self.assertEqual(gem.seen_problems[0], gem.seen_problems[1])
        self.assertIn("Output stuck low", gem.seen_problems[0])
        self.assertIn("9.0", gem.seen_problems[0])
        self.assertEqual(store.get(sid).perception_state, "completed")
        self.assertEqual(store.get(sid).ai_request_count, 2)

        # Retrying again once perception is completed returns 409
        r_retry2 = client.post(
            f"/api/sessions/{sid}/retry-perception",
            files={"image": ("c.png", _png_bytes(), "image/png")},
        )
        self.assertEqual(r_retry2.status_code, 409)

    def test_blocking_provider_does_not_block_health_on_event_loop(self):
        import asyncio
        import time
        import httpx

        class _SlowGeminiStub(_StubGeminiService):
            def perceive_circuit(self, raw_image_bytes: bytes, problem_description: str):
                time.sleep(0.45)
                return super().perceive_circuit(raw_image_bytes, problem_description)

        app = create_app(
            settings=_test_settings(),
            store=InMemorySessionStore(ttl_seconds=3600),
            gemini_service=_SlowGeminiStub(),
            diagnostic_service=_StubDiagnosticService(),
        )

        async def _run():
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as ac:
                t0 = time.perf_counter()

                async def _post():
                    return await ac.post(
                        "/api/sessions",
                        files={"image": ("c.png", _png_bytes(), "image/png")},
                        data={"problem": "Slow test"},
                    )

                async def _health_after_delay():
                    await asyncio.sleep(0.05)
                    h_t0 = time.perf_counter()
                    resp = await ac.get("/health")
                    return resp, time.perf_counter() - h_t0

                post_resp, (health_resp, health_elapsed) = await asyncio.gather(
                    _post(), _health_after_delay()
                )
                total_elapsed = time.perf_counter() - t0
                return post_resp, health_resp, health_elapsed, total_elapsed

        post_resp, health_resp, health_elapsed, total_elapsed = asyncio.run(_run())
        self.assertEqual(post_resp.status_code, 201)
        self.assertEqual(health_resp.status_code, 200)
        self.assertGreaterEqual(total_elapsed, 0.4)
        self.assertLess(health_elapsed, 0.25)

    def test_ne555_variant_5v_persistence_continuity_and_incomplete_topology_block(self):
        cfg = _test_settings()
        store = InMemorySessionStore(ttl_seconds=3600)
        app = create_app(
            settings=cfg,
            store=store,
            gemini_service=_StubGeminiService(),
            diagnostic_service=_StubDiagnosticService(),
        )
        client = TestClient(app)

        # 1. Create session with specs supplying variant=NE555 and vcc_volts=5.0
        r_create = client.post(
            "/api/sessions",
            files={"image": ("c.png", _png_bytes(), "image/png")},
            data={"problem": "555 not oscillating", "specs": '{"variant":"NE555","vcc_volts":5.0}'},
        )
        self.assertEqual(r_create.status_code, 201)
        sid = r_create.json()["session_id"]

        # Confirm with explicit NE555, 5.0 V, 5% tolerance, and incomplete timing network (missing RB->Pin6)
        incomplete_model = {
            "topology": "NE555 astable",
            "variant": "NE555",
            "vcc_volts": 5.0,
            "vcc_tolerance_pct": 5.0,
            "components": [
                {"name": "U1", "kind": "IC", "confidence": 1.0, "tag": "OBSERVED"},
                {"name": "RA", "kind": "resistor", "value": 10.0, "unit": "kOhm", "tolerance_pct": 5.0, "confidence": 1.0, "tag": "OBSERVED"},
                {"name": "RB", "kind": "resistor", "value": 47.0, "unit": "kOhm", "tolerance_pct": 5.0, "confidence": 1.0, "tag": "OBSERVED"},
                {"name": "C1", "kind": "capacitor", "value": 10.0, "unit": "uF", "tolerance_pct": 10.0, "confidence": 1.0, "tag": "OBSERVED"},
                {"name": "C2", "kind": "capacitor", "value": 10.0, "unit": "nF", "tolerance_pct": 10.0, "confidence": 1.0, "tag": "OBSERVED"},
            ],
            "connections": [
                {"from_node": "U1.pin_8", "to_node": "VCC", "tag": "OBSERVED"},
                {"from_node": "U1.pin_4", "to_node": "VCC", "tag": "OBSERVED"},
                {"from_node": "U1.pin_1", "to_node": "GND", "tag": "OBSERVED"},
                {"from_node": "RA.terminal_1", "to_node": "VCC", "tag": "OBSERVED"},
                {"from_node": "RA.terminal_2", "to_node": "U1.pin_7", "tag": "OBSERVED"},
                {"from_node": "U1.pin_2", "to_node": "U1.pin_6", "tag": "OBSERVED"},
                # Intentionally omit RB.terminal_2 -> U1.pin_6 and C1.pos -> U1.pin_6
                {"from_node": "RB.terminal_1", "to_node": "U1.pin_7", "tag": "OBSERVED"},
                {"from_node": "C1.neg", "to_node": "GND", "tag": "OBSERVED"},
                {"from_node": "U1.pin_5", "to_node": "C2.terminal_1", "tag": "OBSERVED"},
                {"from_node": "C2.terminal_2", "to_node": "GND", "tag": "OBSERVED"},
            ],
            "missing_info": [],
            "confirmed_by_student": False,
        }

        r_conf = client.post(
            f"/api/sessions/{sid}/confirm",
            json={"circuit_model": incomplete_model, "manual_only": True},
        )
        self.assertEqual(r_conf.status_code, 200)
        conf_circuit = r_conf.json()["circuit_model"]
        self.assertEqual(conf_circuit["variant"], "NE555")
        self.assertEqual(conf_circuit["vcc_volts"], 5.0)
        self.assertTrue(conf_circuit["confirmed_by_student"])

        # Verify GET session preserves NE555 and 5.0 V
        r_get = client.get(f"/api/sessions/{sid}")
        self.assertEqual(r_get.status_code, 200)
        self.assertEqual(r_get.json()["confirmed_circuit"]["variant"], "NE555")
        self.assertEqual(r_get.json()["confirmed_circuit"]["vcc_volts"], 5.0)

        # Incompatible unit for T1 (expected V, sending CONTINUITY) is rejected with HTTP 400
        r_bad_unit = client.post(
            f"/api/sessions/{sid}/observations",
            json={"test_id": "T1", "measured_value": "CONTINUITY", "unit": "CONTINUITY"},
        )
        self.assertEqual(r_bad_unit.status_code, 400)

        # Submit T1 (5.0 V) -> MATCH -> T2 (Hz) issued
        r_obs1 = client.post(
            f"/api/sessions/{sid}/observations",
            json={"test_id": "T1", "measured_value": 5.0, "unit": "V"},
        )
        self.assertEqual(r_obs1.status_code, 200)
        self.assertEqual(r_obs1.json()["verdict"]["verdict"], "MATCH")

        # Submit T2 (Hz for RA=10k, RB=47k, C1=10uF -> ~1.3872 Hz) -> MATCH,
        # but incomplete timing network MUST NOT resolve session!
        r_obs2 = client.post(
            f"/api/sessions/{sid}/observations",
            json={"test_id": "T2", "measured_value": 1.387, "unit": "Hz"},
        )
        self.assertEqual(r_obs2.status_code, 200)
        self.assertEqual(r_obs2.json()["verdict"]["verdict"], "MATCH")
        self.assertNotEqual(r_obs2.json()["status"], "Resolved")

        # Evidence & report preserve confirmed variant, VCC, and measurements
        r_rep = client.get(f"/api/sessions/{sid}/report")
        self.assertEqual(r_rep.status_code, 200)
        rep = r_rep.json()
        self.assertFalse(rep["verified"])
        self.assertEqual(rep["confirmed_circuit"]["variant"], "NE555")
        self.assertEqual(rep["confirmed_circuit"]["vcc_volts"], 5.0)
        self.assertEqual(len(rep["measurements"]), 2)

    def test_continuity_test_generation_valid_submission_and_unit_rejection(self):
        from app.models.diagnostic import InitialDiagnosisResponse, ProposedHypothesis, ProposedTestPlan
        from app.models.hypothesis import HypothesisStatus
        from app.services.diagnostic_service import DiagnosticService

        class _ContinuityDiagStub(DiagnosticService):
            def __init__(self):
                pass

            def generate_initial_diagnosis(self, *, problem_description, confirmed_circuit):
                from app.models.hypothesis import Hypothesis
                from app.services.diagnostic_service import _build_verified_test_step

                hyps = [
                    Hypothesis(
                        id="H1",
                        title="Open trace between U1 Pin 6 and C1 positive terminal",
                        evidence_summary="Timing node continuity unverified",
                        tag=ClaimTag.ASSUMED,
                        status=HypothesisStatus.OPEN,
                    )
                ]
                plan = ProposedTestPlan(
                    test_id="T1",
                    objective="Verify continuity between U1 Pin 6 and C1 positive terminal",
                    instrument="Multimeter (Continuity / Resistance mode, Power OFF)",
                    test_point="U1 Pin 6 to C1.pos",
                    procedure=["Power OFF circuit.", "Measure continuity between Pin 6 and C1.pos."],
                    expected_result="CONTINUITY",
                    safety="Ensure circuit power is OFF before continuity testing.",
                    investigates_hypothesis_ids=["H1"],
                    reason_for_selection="Check timing node connection.",
                    quantity="continuity",
                )
                t1 = _build_verified_test_step(confirmed_circuit, plan, {"H1"})
                return hyps, t1, "Check continuity first."

            def generate_followup_diagnosis(self, **kwargs):
                return [], None, "Recorded continuity result."

        cfg = _test_settings()
        store = InMemorySessionStore(ttl_seconds=3600)
        app = create_app(
            settings=cfg,
            store=store,
            gemini_service=_StubGeminiService(),
            diagnostic_service=_ContinuityDiagStub(),
        )
        client = TestClient(app)

        r_create = client.post(
            "/api/sessions",
            files={"image": ("c.png", _png_bytes(), "image/png")},
            data={"problem": "Check continuity"},
        )
        sid = r_create.json()["session_id"]
        r_conf = client.post(
            f"/api/sessions/{sid}/confirm",
            json={"circuit_model": r_create.json()["circuit_model"]},
        )
        self.assertEqual(r_conf.status_code, 200)
        self.assertEqual(r_conf.json()["first_test"]["expected_unit"], "CONTINUITY")

        # Submitting V for a CONTINUITY test is rejected (HTTP 400)
        r_bad = client.post(
            f"/api/sessions/{sid}/observations",
            json={"test_id": "T1", "measured_value": 5.0, "unit": "V"},
        )
        self.assertEqual(r_bad.status_code, 400)

        # Submitting valid CONTINUITY succeeds with MATCH and preserves evidence
        r_ok = client.post(
            f"/api/sessions/{sid}/observations",
            json={"test_id": "T1", "measured_value": "CONTINUITY", "unit": "CONTINUITY"},
        )
        self.assertEqual(r_ok.status_code, 200)
        self.assertEqual(r_ok.json()["verdict"]["verdict"], "MATCH")
        self.assertEqual(r_ok.json()["observation"]["measurement"]["unit"], "CONTINUITY")



if __name__ == "__main__":
    unittest.main()
