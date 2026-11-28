import json
import unittest
from types import SimpleNamespace

from app.core.config import Settings
from app.models.circuit import CircuitModel, ClaimTag, ComponentSpec
from app.models.hypothesis import Hypothesis, HypothesisStatus
from app.models.observation import ComparisonVerdict, MeasurementInput, MeasurementUnit, VerdictType
from app.models.session import TestStep
from app.services.diagnostic_service import DiagnosticService, DiagnosticValidationError
from app.services.gemini_service import GeminiServiceError, GeminiTimeoutError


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


def _confirmed_ne555(vcc_tolerance_pct: float | None = 2.0) -> CircuitModel:
    return CircuitModel(
        topology="NE555 astable",
        variant="NE555",
        vcc_volts=9.0,
        vcc_tolerance_pct=vcc_tolerance_pct,
        components=[
            ComponentSpec(name="U1", kind="IC", confidence=0.95, tag=ClaimTag.OBSERVED),
            ComponentSpec(
                name="RA", kind="resistor", value=1.0, unit="kOhm",
                tolerance_pct=5.0, confidence=0.9, tag=ClaimTag.OBSERVED
            ),
            ComponentSpec(
                name="RB", kind="resistor", value=10.0, unit="kOhm",
                tolerance_pct=5.0, confidence=0.9, tag=ClaimTag.OBSERVED
            ),
            ComponentSpec(
                name="C", kind="capacitor", value=10.0, unit="uF",
                tolerance_pct=10.0, confidence=0.9, tag=ClaimTag.OBSERVED
            ),
        ],
        confirmed_by_student=True,
    )


def _confirmed_unknown_ic() -> CircuitModel:
    return CircuitModel(
        topology="LM358 amplifier",
        variant="LM358",
        vcc_volts=9.0,
        components=[
            ComponentSpec(name="U1", kind="op-amp", confidence=0.9, tag=ClaimTag.OBSERVED)
        ],
        confirmed_by_student=True,
    )


def _valid_initial_json(pin_number: int | None = 4, expected_result: str = "9.0 V") -> str:
    return json.dumps({
        "hypotheses": [
            {
                "hypothesis_id": "H1",
                "title": "Pin 4 RESET pulled low",
                "explanation": "Reset pin held low disables output oscillation.",
                "evidence": "Pin 4 jumper unclear in image",
                "claim_tag": "ASSUMED",
                "missing_information": ["Pin 4 voltage"],
                "initial_status": "open",
                "confidence": 0.7,
                "why_investigate": "Quick DC voltage check.",
            }
        ],
        "first_test": {
            "test_id": "T1",
            "objective": "Measure Pin 4 DC voltage",
            "instrument": "Multimeter",
            "test_point": "Pin 4 to GND",
            "procedure": ["Set DMM to DC V", "Probe Pin 4 relative to Pin 1"],
            "expected_result": expected_result,
            "safety": "Check supply polarity first.",
            "investigates_hypothesis_ids": ["H1"],
            "reason_for_selection": "Verifies reset state.",
            "pin_number": pin_number,
            "quantity": "voltage",
            "is_repeat": False,
        },
        "missing_information": ["Pin 4 voltage"],
        "diagnostic_notes": "Start with reset pin DC check.",
    })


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


class TestDiagnosticService(unittest.TestCase):
    def test_valid_ne555_initial_diagnosis_uses_backend_reference_pack(self):
        resp = SimpleNamespace(output_text=_valid_initial_json(pin_number=4))
        svc = DiagnosticService(
            settings=_test_settings(),
            client_factory=lambda k, t: _FakeClient(_FakeInteractions(response=resp)),
        )
        hyps, test, notes = svc.generate_initial_diagnosis(
            problem_description="No output", confirmed_circuit=_confirmed_ne555()
        )
        self.assertEqual(len(hyps), 1)
        self.assertEqual(hyps[0].id, "H1")
        # Expected value derived deterministically from NE555 pack with explicit supply tolerance
        self.assertEqual(test.expected_numeric, 9.0)
        self.assertEqual(test.expected_unit, "V")
        self.assertEqual(test.tolerance_pct, 2.0)
        self.assertIn("explicit ±2.0% supply tolerance", test.tolerance_justification or "")

    def test_missing_supply_tolerance_returns_unknown_and_inconclusive(self):
        from app.services.analyser import compare_measurement

        resp = SimpleNamespace(output_text=_valid_initial_json(pin_number=4))
        svc = DiagnosticService(
            settings=_test_settings(),
            client_factory=lambda k, t: _FakeClient(_FakeInteractions(response=resp)),
        )
        _, test, _ = svc.generate_initial_diagnosis(
            problem_description="No output",
            confirmed_circuit=_confirmed_ne555(vcc_tolerance_pct=None),
        )
        self.assertEqual(test.expected_result_text, "Unknown")
        self.assertIsNone(test.expected_numeric)
        self.assertIsNone(test.tolerance_pct)
        self.assertIsNone(test.tolerance_justification)

        verdict = compare_measurement(
            expected_value=test.expected_numeric,
            expected_unit=test.expected_unit,
            measured_value=9.0,
            measured_unit="V",
            tolerance_pct=test.tolerance_pct,
            tolerance_justification=test.tolerance_justification,
        )
        self.assertEqual(verdict.verdict, VerdictType.INCONCLUSIVE)

    def test_unjustified_tolerance_produces_inconclusive(self):
        from app.services.analyser import compare_measurement

        verdict = compare_measurement(
            expected_value=9.0,
            expected_unit="V",
            measured_value=9.0,
            measured_unit="V",
            tolerance_pct=5.0,
            tolerance_justification=None,
        )
        self.assertEqual(verdict.verdict, VerdictType.INCONCLUSIVE)

    def test_unsupported_ic_never_gets_fabricated_expected_values(self):
        # Even if AI proposes a guessed expected_result/pin_number, backend overrides to Unknown/None
        resp = SimpleNamespace(
            output_text=_valid_initial_json(pin_number=4, expected_result="4.5 V (AI guess)"),
        )
        svc = DiagnosticService(
            settings=_test_settings(),
            client_factory=lambda k, t: _FakeClient(_FakeInteractions(response=resp)),
        )
        _, test, _ = svc.generate_initial_diagnosis(
            problem_description="Op-amp not working",
            confirmed_circuit=_confirmed_unknown_ic(),
        )
        self.assertEqual(test.expected_result_text, "Unknown")
        self.assertIsNone(test.expected_numeric)
        self.assertIsNone(test.expected_unit)
        self.assertIsNone(test.tolerance_pct)

    def test_invalid_hypothesis_id_confidence_and_status_rejected(self):
        bad_hid = json.loads(_valid_initial_json())
        bad_hid["first_test"]["investigates_hypothesis_ids"] = ["H_MISSING"]
        svc1 = DiagnosticService(
            settings=_test_settings(),
            client_factory=lambda k, t: _FakeClient(
                _FakeInteractions(response=SimpleNamespace(output_text=json.dumps(bad_hid)))
            ),
        )
        with self.assertRaises(DiagnosticValidationError):
            svc1.generate_initial_diagnosis(
                problem_description="x", confirmed_circuit=_confirmed_ne555()
            )

        bad_conf = json.loads(_valid_initial_json())
        bad_conf["hypotheses"][0]["confidence"] = 1.5
        svc2 = DiagnosticService(
            settings=_test_settings(),
            client_factory=lambda k, t: _FakeClient(
                _FakeInteractions(response=SimpleNamespace(output_text=json.dumps(bad_conf)))
            ),
        )
        with self.assertRaises(DiagnosticValidationError):
            svc2.generate_initial_diagnosis(
                problem_description="x", confirmed_circuit=_confirmed_ne555()
            )

        bad_status = json.loads(_valid_initial_json())
        bad_status["hypotheses"][0]["initial_status"] = "resolved"
        svc3 = DiagnosticService(
            settings=_test_settings(),
            client_factory=lambda k, t: _FakeClient(
                _FakeInteractions(response=SimpleNamespace(output_text=json.dumps(bad_status)))
            ),
        )
        with self.assertRaises(DiagnosticValidationError):
            svc3.generate_initial_diagnosis(
                problem_description="x", confirmed_circuit=_confirmed_ne555()
            )

        bad_ne555_pin = json.loads(_valid_initial_json(pin_number=12))
        svc4 = DiagnosticService(
            settings=_test_settings(),
            client_factory=lambda k, t: _FakeClient(
                _FakeInteractions(response=SimpleNamespace(output_text=json.dumps(bad_ne555_pin)))
            ),
        )
        with self.assertRaises(DiagnosticValidationError):
            svc4.generate_initial_diagnosis(
                problem_description="x", confirmed_circuit=_confirmed_ne555()
            )

    def test_gemini_diagnostic_failure_and_timeout(self):
        svc_err = DiagnosticService(
            settings=_test_settings(),
            client_factory=lambda k, t: _FakeClient(
                _FakeInteractions(exc=RuntimeError("API down"))
            ),
        )
        with self.assertRaises(GeminiServiceError):
            svc_err.generate_initial_diagnosis(
                problem_description="x", confirmed_circuit=_confirmed_ne555()
            )

        svc_to = DiagnosticService(
            settings=_test_settings(),
            client_factory=lambda k, t: _FakeClient(
                _FakeInteractions(exc=TimeoutError("timed out"))
            ),
        )
        with self.assertRaises(GeminiTimeoutError):
            svc_to.generate_initial_diagnosis(
                problem_description="x", confirmed_circuit=_confirmed_ne555()
            )

    def test_followup_unknown_hypothesis_id_rejected(self):
        followup_json = json.dumps({
            "hypothesis_updates": [
                {
                    "hypothesis_id": "H_UNKNOWN",
                    "proposed_status": "eliminated",
                    "evidence": "9V measured",
                    "reasoning": "Reset is high",
                }
            ],
            "next_test": None,
            "diagnostic_notes": "Done.",
        })
        svc = DiagnosticService(
            settings=_test_settings(),
            client_factory=lambda k, t: _FakeClient(
                _FakeInteractions(response=SimpleNamespace(output_text=followup_json))
            ),
        )
        with self.assertRaises(DiagnosticValidationError):
            svc.generate_followup_diagnosis(
                problem_description="x",
                confirmed_circuit=_confirmed_ne555(),
                hypotheses=[
                    Hypothesis(
                        id="H1",
                        title="Reset low",
                        evidence_summary="Unclear",
                        status=HypothesisStatus.OPEN,
                    )
                ],
                existing_tests=[
                    TestStep(
                        test_id="T1",
                        objective="Check Pin 4",
                        instrument="DMM",
                        test_point="Pin 4",
                        procedure=["Measure"],
                        safety="Be careful",
                        investigates_hypothesis_ids=["H1"],
                    )
                ],
                latest_measurement=MeasurementInput(
                    test_id="T1", target_quantity="Pin 4", value=9.0, unit=MeasurementUnit.V
                ),
                latest_verdict=ComparisonVerdict(
                    verdict_id="vrd_1",
                    verdict=VerdictType.MATCH,
                    expected_value=9.0,
                    expected_unit="V",
                    measured_value=9.0,
                    measured_unit="V",
                    tolerance_abs=0.45,
                    tolerance_pct=5.0,
                    tolerance_justification="Supply ±5%",
                    within_tolerance=True,
                    reasoning="Match",
                ),
            )


if __name__ == "__main__":
    unittest.main()
