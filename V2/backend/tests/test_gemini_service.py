import io
import json
import os
import unittest
from types import SimpleNamespace

from PIL import Image

from app.core.config import Settings
from app.models.circuit import ClaimTag
from app.models.perception import CircuitPerceptionResponse
from app.services.gemini_service import (
    GeminiConfigurationError,
    GeminiService,
    GeminiServiceError,
    GeminiTimeoutError,
)
from app.services.perception_validator import (
    PerceptionValidationError,
    validate_and_convert_perception,
)


def _sample_png() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (16, 16), color=(10, 40, 20)).save(buf, format="PNG")
    return buf.getvalue()


def _valid_perception_dict() -> dict:
    return {
        "components": [
            {
                "component_id": "U1",
                "component_type": "IC",
                "visible_label": "NE555P",
                "interpreted_value": None,
                "unit": None,
                "confidence": 0.92,
                "evidence": "8-pin DIP IC with readable NE555P top marking",
                "classification": "OBSERVED",
            },
            {
                "component_id": "R1",
                "component_type": "resistor",
                "visible_label": None,
                "interpreted_value": None,
                "unit": None,
                "confidence": 0.65,
                "evidence": "Axial resistor present; color bands blurred",
                "classification": "OBSERVED",
            },
        ],
        "connections": [
            {
                "source_component_id": "U1",
                "source_terminal": "pin_7",
                "destination_component_id": "R1",
                "destination_terminal": "lead_1",
                "confidence": 0.85,
                "evidence": "Direct jumper in same breadboard row",
                "visibility": "clearly_visible",
                "classification": "OBSERVED",
            },
            {
                "source_component_id": "U1",
                "source_terminal": "pin_4",
                "destination_component_id": "R1",
                "destination_terminal": "lead_2",
                "confidence": 0.3,
                "evidence": "Wires cross behind capacitor",
                "visibility": "ambiguous",
                "classification": "OBSERVED",
            },
        ],
        "topology": {
            "proposed_type": "NE555 astable",
            "confidence": 0.7,
            "supporting_evidence": "8-pin timer with RC timing network",
            "alternative_interpretations": ["NE555 monostable"],
        },
        "missing_information": [
            "R1 color bands unreadable",
            "Supply voltage VCC not visible",
        ],
        "overall_confidence": 0.62,
        "overall_confidence_explanation": "IC is clear, but resistor value and one wire are obscured.",
    }


def _test_settings(api_key: str | None = "test-key-not-real") -> Settings:
    return Settings(
        gemini_api_key=api_key,
        gemini_model_id="gemini-3.8-flash",
        gemini_max_output_tokens=1024,
        gemini_timeout_seconds=10.0,
        max_image_bytes=1024 * 1024,
    )


class _FakeInteractions:
    def __init__(self, response=None, exc: Exception | None = None):
        self._response = response
        self._exc = exc

    def create(self, **kwargs):
        if self._exc is not None:
            raise self._exc
        return self._response


class _FakeClient:
    def __init__(self, interactions_obj):
        self.interactions = interactions_obj


class TestGeminiServiceAndValidator(unittest.TestCase):
    def test_valid_structured_response_and_unconfirmed_model(self):
        payload = json.dumps(_valid_perception_dict())
        fake_resp = SimpleNamespace(output_text=payload)
        service = GeminiService(
            settings=_test_settings(),
            client_factory=lambda k, t: _FakeClient(_FakeInteractions(response=fake_resp)),
        )

        result = service.perceive_circuit(_sample_png(), "LED not blinking")
        self.assertFalse(result.circuit_model.confirmed_by_student)
        self.assertEqual(result.circuit_model.topology, "NE555 astable")
        self.assertEqual(len(result.circuit_model.components), 2)
        # Unreadable resistor value must remain None
        self.assertIsNone(result.circuit_model.components[1].value)
        self.assertIsNone(result.circuit_model.components[1].unit)
        # Ambiguous connection must be downgraded to ASSUMED and never confirmed
        self.assertEqual(result.circuit_model.connections[0].tag, ClaimTag.OBSERVED)
        self.assertEqual(result.circuit_model.connections[1].tag, ClaimTag.ASSUMED)
        self.assertIn("[AMBIGUOUS]", result.circuit_model.connections[1].notes or "")

    def test_unverifiable_connection_added_to_missing_info(self):
        data = _valid_perception_dict()
        data["connections"][1]["visibility"] = "unverifiable"
        perception, model = validate_and_convert_perception(data)
        self.assertEqual(model.connections[1].tag, ClaimTag.ASSUMED)
        self.assertTrue(
            any("Unverifiable connection" in m for m in model.missing_info)
        )

    def test_malformed_json_rejected(self):
        with self.assertRaises(PerceptionValidationError):
            validate_and_convert_perception("{not valid json")
        with self.assertRaises(PerceptionValidationError):
            validate_and_convert_perception("   ")

    def test_incomplete_structured_response_is_rejected(self):
        incomplete = _valid_perception_dict()
        del incomplete["topology"]
        service = GeminiService(
            settings=_test_settings(),
            client_factory=lambda _key, _timeout: _FakeClient(
                _FakeInteractions(response=SimpleNamespace(output_text=json.dumps(incomplete)))
            ),
        )

        with self.assertRaisesRegex(GeminiServiceError, "Invalid structured output"):
            service.perceive_circuit(_sample_png(), "LED not blinking")

    def test_invalid_confidence_values_rejected(self):
        for bad_conf in (-0.1, 1.5, float("nan")):
            data = _valid_perception_dict()
            data["overall_confidence"] = bad_conf
            with self.assertRaises(PerceptionValidationError):
                validate_and_convert_perception(data)

    def test_invalid_component_reference_in_connection_rejected(self):
        data = _valid_perception_dict()
        data["connections"][0]["destination_component_id"] = "R_NONEXISTENT"
        with self.assertRaises(PerceptionValidationError):
            validate_and_convert_perception(data)

    def test_missing_api_key_raises_configuration_error(self):
        service = GeminiService(settings=_test_settings(api_key=None))
        with self.assertRaises(GeminiConfigurationError):
            service.perceive_circuit(_sample_png(), "Check circuit")

    def test_api_failure_and_timeout_handled_gracefully(self):
        svc_err = GeminiService(
            settings=_test_settings(),
            client_factory=lambda k, t: _FakeClient(
                _FakeInteractions(exc=RuntimeError("503 service unavailable"))
            ),
        )
        with self.assertRaises(GeminiServiceError):
            svc_err.perceive_circuit(_sample_png(), "Check circuit")

        svc_timeout = GeminiService(
            settings=_test_settings(),
            client_factory=lambda k, t: _FakeClient(
                _FakeInteractions(exc=TimeoutError("request timed out"))
            ),
        )
        with self.assertRaises(GeminiTimeoutError):
            svc_timeout.perceive_circuit(_sample_png(), "Check circuit")

    def test_interactions_create_safeguards_and_no_groq_fallback(self):
        from app.models.circuit import CircuitModel, ComponentSpec
        from app.services.ai_usage import AIProviderUnavailableError
        from app.services.diagnostic_service import DiagnosticService
        from app.services.gemini_service import _default_client_factory

        # 1. Default client factory disables SDK retries (attempts=0 normalizes to 1 total attempt / 0 retries)
        real_client = _default_client_factory("dummy-key", 15.0)
        http_opts = real_client._api_client._http_options
        self.assertEqual(http_opts.retry_options.attempts, 1)

        # 2. Perception passes automatic_continuation=False and store=False
        seen_perc_kwargs = []

        class _RecordingInteractions:
            def __init__(self, output_text: str):
                self._output_text = output_text

            def create(self, **kwargs):
                seen_perc_kwargs.append(kwargs)
                return SimpleNamespace(output_text=self._output_text)

        svc = GeminiService(
            settings=_test_settings(),
            client_factory=lambda k, t: SimpleNamespace(
                interactions=_RecordingInteractions(json.dumps(_valid_perception_dict()))
            ),
        )
        svc.perceive_circuit(_sample_png(), "LED off")
        self.assertEqual(len(seen_perc_kwargs), 1)
        self.assertIs(seen_perc_kwargs[0]["automatic_continuation"], False)
        self.assertIs(seen_perc_kwargs[0]["store"], False)
        self.assertNotIn("response_mime_type", seen_perc_kwargs[0])
        self.assertEqual(seen_perc_kwargs[0]["response_format"]["type"], "text")
        self.assertEqual(seen_perc_kwargs[0]["response_format"]["mime_type"], "application/json")
        self.assertEqual(
            seen_perc_kwargs[0]["response_format"]["schema"],
            CircuitPerceptionResponse.model_json_schema(),
        )

        # 3. DiagnosticService passes automatic_continuation=False and store=False,
        #    keeps bounded retry, and never falls back to Groq on 503
        seen_diag_kwargs = []

        class _503Err(RuntimeError):
            status_code = 503

        class _Failing503Interactions:
            def create(self, **kwargs):
                seen_diag_kwargs.append(kwargs)
                raise _503Err("Service unavailable")

        def _fail_if_groq_called(_k, _t):
            raise AssertionError("Groq fallback must never be invoked for AI_PROVIDER=gemini")

        diag_svc = DiagnosticService(
            settings=Settings(
                ai_provider="gemini",
                gemini_api_key="test-key",
                groq_api_key="groq-key-ignored",
                max_ai_retries=1,
                max_retry_delay_seconds=0.01,
            ),
            client_factory=lambda k, t: SimpleNamespace(
                interactions=_Failing503Interactions()
            ),
            groq_client_factory=_fail_if_groq_called,
        )
        circuit = CircuitModel(
            topology="NE555 astable",
            variant="NE555",
            vcc_volts=9.0,
            components=[ComponentSpec(name="U1", kind="IC", confidence=0.9, tag=ClaimTag.OBSERVED)],
            confirmed_by_student=True,
        )
        with self.assertRaises(AIProviderUnavailableError):
            diag_svc.generate_initial_diagnosis(
                problem_description="LED off", confirmed_circuit=circuit
            )
        # 1 initial + 1 bounded retry = 2 calls, both with automatic_continuation=False and store=False
        self.assertEqual(len(seen_diag_kwargs), 2)
        for kw in seen_diag_kwargs:
            self.assertIs(kw["automatic_continuation"], False)
            self.assertIs(kw["store"], False)
            self.assertNotIn("response_mime_type", kw)
            self.assertEqual(kw["response_format"]["type"], "text")
            self.assertEqual(kw["response_format"]["mime_type"], "application/json")
            self.assertIn("schema", kw["response_format"])

    def test_bad_request_error_diagnostics_redact_secrets_and_capture_status(self):
        class BadRequestError(RuntimeError):
            status_code = 400

        class _BadReqInteractions:
            def create(self, **kwargs):
                raise BadRequestError("Invalid response_format field near AIzaFakeSecretKey12345")

        svc = GeminiService(
            settings=Settings(
                ai_provider="gemini",
                gemini_api_key="AIzaFakeSecretKey12345",
                gemini_model_id="gemini-3.5-flash-lite",
                max_ai_retries=1,
            ),
            client_factory=lambda k, t: SimpleNamespace(
                interactions=_BadReqInteractions()
            ),
        )
        with self.assertLogs("app.services", level="WARNING") as cm:
            with self.assertRaises(GeminiServiceError):
                svc.perceive_circuit(_sample_png(), "SECRET_PROMPT_TEXT")

        joined = "\n".join(cm.output)
        self.assertIn("status=400", joined)
        self.assertIn("BadRequestError", joined)
        self.assertIn("[REDACTED_KEY]", joined)
        self.assertNotIn("AIzaFakeSecretKey12345", joined)
        self.assertNotIn("SECRET_PROMPT_TEXT", joined)

    def test_successful_perception_and_diagnostic_observability_logs(self):
        from app.models.circuit import CircuitModel, ComponentSpec
        from app.services.diagnostic_service import DiagnosticService

        # 1. Perception success log
        perc_usage = SimpleNamespace(
            input_tokens=1502, output_tokens=656, total_tokens=2158
        )
        perc_resp = SimpleNamespace(
            output_text=json.dumps(_valid_perception_dict()),
            status="completed",
            usage=perc_usage,
        )
        perc_svc = GeminiService(
            settings=Settings(
                gemini_api_key="super-secret-api-key-123",
                gemini_model_id="gemini-3.5-flash-lite",
            ),
            client_factory=lambda k, t: SimpleNamespace(
                interactions=SimpleNamespace(create=lambda **kw: perc_resp)
            ),
        )
        with self.assertLogs("app.services.ai_usage", level="INFO") as cm_perc:
            perc_svc.perceive_circuit(_sample_png(), "SECRET_PROBLEM_TEXT")
        perc_logs = "\n".join(cm_perc.output)
        self.assertIn("AI provider success:", perc_logs)
        self.assertIn("provider=gemini", perc_logs)
        self.assertIn("model=gemini-3.5-flash-lite", perc_logs)
        self.assertIn("operation=perception", perc_logs)
        self.assertIn("status=200", perc_logs)
        self.assertIn("app_status=completed", perc_logs)
        self.assertIn("attempts=1", perc_logs)
        self.assertIn("automatic_continuation=False", perc_logs)
        self.assertIn("in_tok=1502", perc_logs)
        self.assertIn("out_tok=656", perc_logs)
        self.assertIn("total_tok=2158", perc_logs)
        self.assertIn("latency_ms=", perc_logs)
        self.assertNotIn("super-secret-api-key-123", perc_logs)
        self.assertNotIn("SECRET_PROBLEM_TEXT", perc_logs)
        self.assertNotIn("NE555P", perc_logs)

        # 2. Diagnostic generation success log
        diag_payload = {
            "hypotheses": [
                {
                    "hypothesis_id": "H1",
                    "title": "Pin 4 reset low",
                    "explanation": "Reset pin held low disables output",
                    "evidence": "LED off",
                    "claim_tag": "ASSUMED",
                    "initial_status": "open",
                    "why_investigate": "Check reset pin",
                    "confidence": 0.7,
                }
            ],
            "first_test": {
                "test_id": "T1",
                "objective": "Measure Pin 4 voltage",
                "instrument": "Multimeter",
                "test_point": "Pin 4 to GND",
                "procedure": ["Measure DC volts"],
                "expected_result": "9.0 V",
                "expected_behavior": "9.0 V",
                "reason_for_selection": "Verify reset pin is tied high",
                "pin_number": 4,
                "safety": "Verify polarity",
                "investigates_hypothesis_ids": ["H1"],
                "is_repeat": False,
                "repeat_reason": None,
            },
            "diagnostic_notes": "SECRET_RAW_DIAG_NOTE",
        }
        diag_usage = SimpleNamespace(
            input_tokens=800, output_tokens=320, total_tokens=1120
        )
        diag_resp = SimpleNamespace(
            output_text=json.dumps(diag_payload),
            status="completed",
            usage=diag_usage,
        )
        diag_svc = DiagnosticService(
            settings=Settings(
                ai_provider="gemini",
                gemini_api_key="super-secret-api-key-123",
                gemini_model_id="gemini-3.5-flash-lite",
            ),
            client_factory=lambda k, t: SimpleNamespace(
                interactions=SimpleNamespace(create=lambda **kw: diag_resp)
            ),
        )
        circuit = CircuitModel(
            topology="NE555 astable",
            variant="NE555",
            vcc_volts=9.0,
            vcc_tolerance_pct=5.0,
            components=[
                ComponentSpec(name="U1", kind="IC", confidence=0.9, tag=ClaimTag.OBSERVED)
            ],
            confirmed_by_student=True,
        )
        with self.assertLogs("app.services.ai_usage", level="INFO") as cm_diag:
            diag_svc.generate_initial_diagnosis(
                problem_description="SECRET_PROBLEM_TEXT",
                confirmed_circuit=circuit,
            )
        diag_logs = "\n".join(cm_diag.output)
        self.assertIn("AI provider success:", diag_logs)
        self.assertIn("provider=gemini", diag_logs)
        self.assertIn("model=gemini-3.5-flash-lite", diag_logs)
        self.assertIn("operation=initial_diagnosis", diag_logs)
        self.assertIn("status=200", diag_logs)
        self.assertIn("app_status=completed", diag_logs)
        self.assertIn("attempts=1", diag_logs)
        self.assertIn("automatic_continuation=False", diag_logs)
        self.assertIn("in_tok=800", diag_logs)
        self.assertIn("out_tok=320", diag_logs)
        self.assertIn("total_tok=1120", diag_logs)
        self.assertNotIn("super-secret-api-key-123", diag_logs)
        self.assertNotIn("SECRET_PROBLEM_TEXT", diag_logs)
        self.assertNotIn("SECRET_RAW_DIAG_NOTE", diag_logs)

    @unittest.skipUnless(
        os.getenv("RUN_LIVE_GEMINI_TESTS") == "1" and bool(os.getenv("GEMINI_API_KEY")),
        "Optional live Gemini API test; set RUN_LIVE_GEMINI_TESTS=1 and GEMINI_API_KEY to run.",
    )
    def test_optional_live_gemini_perception(self):
        sample_path = os.path.abspath(
            os.path.join(os.path.dirname(__file__), "..", "..", "..", "circuit.png")
        )
        with open(sample_path, "rb") as f:
            raw = f.read()
        service = GeminiService()
        result = service.perceive_circuit(raw, "LED is not lighting up.")
        self.assertFalse(result.circuit_model.confirmed_by_student)
        self.assertGreaterEqual(result.perception.overall_confidence, 0.0)


if __name__ == "__main__":
    unittest.main()
