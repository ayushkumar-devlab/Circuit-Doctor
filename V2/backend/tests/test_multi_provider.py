import io
import json
import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from fastapi.testclient import TestClient
from PIL import Image

from app.core.config import Settings, get_settings
from app.main import create_app
from app.models.circuit import CircuitModel, ClaimTag, ComponentSpec
from app.models.observation import VerdictType
from app.services.analyser import compare_measurement
from app.services.diagnostic_service import DiagnosticService, DiagnosticValidationError
from app.services.gemini_service import (
    GeminiConfigurationError,
    GeminiService,
    GeminiServiceError,
    GeminiTimeoutError,
)
from app.services.groq_service import GroqService
from app.services.session_store import InMemorySessionStore


def _png_bytes() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (24, 24), color=(15, 90, 40)).save(buf, format="PNG")
    return buf.getvalue()


def _valid_perception_json() -> str:
    return json.dumps({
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
            },
            {
                "component_id": "RA",
                "component_type": "resistor",
                "visible_label": "1k",
                "interpreted_value": 1.0,
                "unit": "kOhm",
                "confidence": 0.8,
                "evidence": "Color bands visible",
                "classification": "OBSERVED",
            },
        ],
        "connections": [
            {
                "source_component_id": "U1",
                "source_terminal": "pin_4",
                "destination_component_id": "RA",
                "destination_terminal": "lead_1",
                "confidence": 0.4,
                "evidence": "Wire obscured",
                "visibility": "ambiguous",
                "classification": "OBSERVED",
            }
        ],
        "topology": {
            "proposed_type": "NE555 astable",
            "confidence": 0.8,
            "supporting_evidence": "Timer + RC network",
            "alternative_interpretations": [],
        },
        "missing_information": ["VCC voltage unknown"],
        "overall_confidence": 0.78,
        "overall_confidence_explanation": "Clear layout.",
    })


def _valid_initial_diag_json(pin_number: int = 4) -> str:
    return json.dumps({
        "hypotheses": [
            {
                "hypothesis_id": "H1",
                "title": "Pin 4 RESET pulled low",
                "explanation": "Reset low disables output.",
                "evidence": "Pin 4 wire ambiguous",
                "claim_tag": "ASSUMED",
                "missing_information": ["Pin 4 voltage"],
                "initial_status": "open",
                "confidence": 0.7,
                "why_investigate": "Quick DC check.",
            }
        ],
        "first_test": {
            "test_id": "T1",
            "objective": "Measure Pin 4 DC voltage",
            "instrument": "Multimeter",
            "test_point": "Pin 4 to GND",
            "procedure": ["Measure Pin 4 relative to GND"],
            "expected_result": "9.0 V",
            "safety": "Check polarity.",
            "investigates_hypothesis_ids": ["H1"],
            "reason_for_selection": "Checks reset state.",
            "pin_number": pin_number,
            "quantity": "voltage",
            "is_repeat": False,
        },
        "missing_information": [],
        "diagnostic_notes": "Start with Pin 4.",
    })


def _confirmed_ne555() -> CircuitModel:
    return CircuitModel(
        topology="NE555 astable",
        variant="NE555",
        vcc_volts=9.0,
        vcc_tolerance_pct=2.0,
        components=[
            ComponentSpec(name="U1", kind="IC", confidence=0.95, tag=ClaimTag.OBSERVED),
        ],
        confirmed_by_student=True,
    )


class _FakeGroqCompletions:
    def __init__(self, content: str | None = None, exc: Exception | None = None):
        self._content = content
        self._exc = exc
        self.last_kwargs = None

    def create(self, **kwargs):
        self.last_kwargs = kwargs
        if self._exc is not None:
            raise self._exc
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=self._content))]
        )


class _FakeGroqClient:
    def __init__(self, completions):
        self.chat = SimpleNamespace(completions=completions)


class TestMultiProviderAI(unittest.TestCase):
    def test_provider_selection_and_env_switching(self):
        with patch.dict(os.environ, {}, clear=True):
            cfg_default = get_settings()
            self.assertEqual(cfg_default.ai_provider, "gemini")
            self.assertEqual(cfg_default.gemini_model_id, "gemini-3.8-flash")
            self.assertEqual(cfg_default.groq_model_id, "qwen/qwen3.8-27b")

        with patch.dict(
            os.environ,
            {
                "AI_PROVIDER": "groq",
                "GROQ_API_KEY": "test-groq-key",
                "GROQ_MODEL_ID": "qwen/qwen3.8-27b",
                "GEMINI_MODEL_ID": "gemini-4-hydrogen",
            },
            clear=True,
        ):
            cfg_groq = get_settings()
            self.assertEqual(cfg_groq.ai_provider, "groq")
            self.assertEqual(cfg_groq.groq_model_id, "qwen/qwen3.8-27b")
            self.assertEqual(cfg_groq.gemini_model_id, "gemini-4-hydrogen")
            app = create_app(settings=cfg_groq, store=InMemorySessionStore())
            self.assertIsInstance(app.state.session_service._gemini, GroqService)

        with self.assertRaises(ValueError):
            create_app(settings=Settings(ai_provider="unknown_provider"), store=InMemorySessionStore())

    def test_missing_provider_credentials(self):
        gemini_svc = GeminiService(settings=Settings(ai_provider="gemini", gemini_api_key=None))
        with self.assertRaises(GeminiConfigurationError):
            gemini_svc.perceive_circuit(_png_bytes(), "LED off")

        groq_svc = GroqService(settings=Settings(ai_provider="groq", groq_api_key=None))
        with self.assertRaises(GeminiConfigurationError):
            groq_svc.perceive_circuit(_png_bytes(), "LED off")

        diag_groq = DiagnosticService(settings=Settings(ai_provider="groq", groq_api_key=None))
        with self.assertRaises(GeminiConfigurationError):
            diag_groq.generate_initial_diagnosis(
                problem_description="LED off",
                confirmed_circuit=_confirmed_ne555(),
            )

    def test_groq_perception_preserves_tags_and_unconfirmed_model(self):
        comp = _FakeGroqCompletions(content=_valid_perception_json())
        svc = GroqService(
            settings=Settings(ai_provider="groq", groq_api_key="test-groq"),
            client_factory=lambda k, t: _FakeGroqClient(comp),
        )
        res = svc.perceive_circuit(_png_bytes(), "LED not blinking")
        self.assertEqual(res.model_id, "qwen/qwen3.8-27b")
        self.assertEqual(comp.last_kwargs["model"], "qwen/qwen3.8-27b")
        self.assertFalse(res.circuit_model.confirmed_by_student)
        # Ambiguous connection downgraded to ASSUMED
        self.assertEqual(res.circuit_model.connections[0].tag, ClaimTag.ASSUMED)

    def test_groq_structured_diagnosis_and_deterministic_verdict_preserved(self):
        comp = _FakeGroqCompletions(content=_valid_initial_diag_json(pin_number=4))
        diag = DiagnosticService(
            settings=Settings(ai_provider="groq", groq_api_key="test-groq"),
            groq_client_factory=lambda k, t: _FakeGroqClient(comp),
        )
        hyps, test, _ = diag.generate_initial_diagnosis(
            problem_description="No output",
            confirmed_circuit=_confirmed_ne555(),
        )
        self.assertEqual(comp.last_kwargs["model"], "qwen/qwen3.8-27b")
        self.assertEqual(hyps[0].id, "H1")
        self.assertEqual(test.expected_numeric, 9.0)
        self.assertEqual(test.tolerance_pct, 2.0)

        verdict = compare_measurement(
            expected_value=test.expected_numeric,
            expected_unit=test.expected_unit,
            measured_value=9.05,
            measured_unit="V",
            tolerance_pct=test.tolerance_pct,
            tolerance_justification=test.tolerance_justification,
        )
        self.assertEqual(verdict.verdict, VerdictType.MATCH)

    def test_groq_invalid_schema_failures_and_no_provider_fallback(self):
        # Invalid JSON / schema
        bad_svc = GroqService(
            settings=Settings(ai_provider="groq", groq_api_key="test-groq"),
            client_factory=lambda k, t: _FakeGroqClient(_FakeGroqCompletions(content="{bad")),
        )
        with self.assertRaises(GeminiServiceError):
            bad_svc.perceive_circuit(_png_bytes(), "x")

        bad_diag = DiagnosticService(
            settings=Settings(
                ai_provider="groq",
                groq_api_key="test-groq",
                gemini_api_key="should-never-fallback",
            ),
            groq_client_factory=lambda k, t: _FakeGroqClient(
                _FakeGroqCompletions(content='{"hypotheses": []}')
            ),
        )
        with self.assertRaises(DiagnosticValidationError):
            bad_diag.generate_initial_diagnosis(
                problem_description="x", confirmed_circuit=_confirmed_ne555()
            )

        # Timeout & API failure do not fall back to Gemini even when GEMINI_API_KEY is set
        timeout_diag = DiagnosticService(
            settings=Settings(
                ai_provider="groq",
                groq_api_key="test-groq",
                gemini_api_key="should-never-fallback",
            ),
            groq_client_factory=lambda k, t: _FakeGroqClient(
                _FakeGroqCompletions(exc=TimeoutError("timed out"))
            ),
        )
        with self.assertRaises(GeminiTimeoutError):
            timeout_diag.generate_initial_diagnosis(
                problem_description="x", confirmed_circuit=_confirmed_ne555()
            )

        # HTTP 503 when Groq selected without key via FastAPI
        app = create_app(
            settings=Settings(ai_provider="groq", groq_api_key=None),
            store=InMemorySessionStore(),
        )
        client = TestClient(app)
        r = client.post(
            "/api/sessions",
            files={"image": ("c.png", _png_bytes(), "image/png")},
            data={"problem": "LED off"},
        )
        self.assertEqual(r.status_code, 503)


if __name__ == "__main__":
    unittest.main()
