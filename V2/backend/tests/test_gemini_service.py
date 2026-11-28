import io
import json
import os
import unittest
from types import SimpleNamespace

from PIL import Image

from app.core.config import Settings
from app.models.circuit import ClaimTag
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
