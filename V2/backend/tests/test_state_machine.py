import unittest

from app.models.circuit import CircuitModel, ClaimTag, ComponentSpec
from app.models.hypothesis import Hypothesis, HypothesisStatus, HypothesisUpdateProposal
from app.models.observation import (
    ComparisonVerdict,
    MeasurementInput,
    MeasurementUnit,
    VerdictType,
)
from app.models.session import DiagnosticSession, SessionStatus, TestStep, WorkflowStep
from app.services.analyser import compare_measurement
from app.services.state_machine import (
    StateTransitionError,
    advance_workflow_step,
    append_diagnostic_log,
    apply_hypothesis_proposals,
    confirm_circuit_model,
    issue_test_step,
    record_observation_and_evaluate,
    register_initial_hypotheses,
    transition_session_status,
)


def _make_session() -> DiagnosticSession:
    return DiagnosticSession(
        session_id="sess_test_123456",
        problem_description="NE555 astable LED not blinking",
        detected_circuit=CircuitModel(
            topology="NE555 astable",
            variant="NE555",
            vcc_volts=9.0,
            components=[
                ComponentSpec(
                    name="RA",
                    kind="resistor",
                    value=1000.0,
                    unit="Ohm",
                    confidence=0.8,
                    tag=ClaimTag.OBSERVED,
                )
            ],
        ),
        hypotheses=[
            Hypothesis(
                id="H1",
                title="Pin 4 RESET pulled low",
                evidence_summary="Reset pin connection unclear",
                tag=ClaimTag.ASSUMED,
                status=HypothesisStatus.OPEN,
            ),
            Hypothesis(
                id="H2",
                title="Timing capacitor open",
                evidence_summary="Cap lead visibility partial",
                tag=ClaimTag.ASSUMED,
                status=HypothesisStatus.OPEN,
            ),
        ],
    )


def _make_test(test_id: str = "T1") -> TestStep:
    return TestStep(
        test_id=test_id,
        objective="Check Pin 4 RESET voltage",
        instrument="Multimeter (DC V)",
        test_point="Pin 4 (RESET) to Pin 1 (GND)",
        procedure=["Set DMM to DC V", "Probe Pin 4 relative to GND"],
        expected_result_text="9.0 V",
        expected_numeric=9.0,
        expected_unit="V",
        tolerance_pct=5.0,
        tolerance_justification="9V supply tolerance ±5%",
        safety="Verify power polarity before probing.",
        investigates_hypothesis_ids=["H1"],
    )


class TestStateMachine(unittest.TestCase):
    def test_pre_confirmation_blocks_tests_observations_and_hypotheses(self):
        session = _make_session()
        with self.assertRaises(StateTransitionError):
            issue_test_step(session, _make_test())

        verdict = compare_measurement(
            expected_value=9.0,
            expected_unit="V",
            measured_value=9.0,
            measured_unit="V",
            tolerance_pct=5.0,
            tolerance_justification="Supply ±5%",
        )
        with self.assertRaises(StateTransitionError):
            record_observation_and_evaluate(
                session,
                MeasurementInput(
                    test_id="T1", target_quantity="Pin 4", value=9.0, unit=MeasurementUnit.V
                ),
                verdict,
            )
        with self.assertRaises(StateTransitionError):
            apply_hypothesis_proposals(
                session,
                [
                    HypothesisUpdateProposal(
                        hypothesis_id="H1",
                        proposed_status=HypothesisStatus.SUPPORTED,
                        reason="Pre-confirm",
                    )
                ],
                verdict=verdict,
            )

    def test_duplicate_and_unknown_test_ids_rejected(self):
        session = _make_session()
        confirm_circuit_model(session, session.detected_circuit)
        issue_test_step(session, _make_test("T1"))
        with self.assertRaises(StateTransitionError):
            issue_test_step(session, _make_test("T1"))

        verdict = compare_measurement(
            expected_value=9.0,
            expected_unit="V",
            measured_value=9.0,
            measured_unit="V",
            tolerance_pct=5.0,
            tolerance_justification="Supply ±5%",
        )
        with self.assertRaises(StateTransitionError):
            record_observation_and_evaluate(
                session,
                MeasurementInput(
                    test_id="T_UNKNOWN",
                    target_quantity="Pin 4",
                    value=9.0,
                    unit=MeasurementUnit.V,
                ),
                verdict,
            )

    def test_confirm_test_match_resolve_and_post_resolution_locks(self):
        session = _make_session()
        confirm_circuit_model(session, session.detected_circuit)
        issue_test_step(session, _make_test("T1"))

        verdict = compare_measurement(
            expected_value=9.0,
            expected_unit="V",
            measured_value=8.95,
            measured_unit="V",
            tolerance_pct=5.0,
            tolerance_justification="Supply tolerance ±5%",
        )
        measurement = MeasurementInput(
            test_id="T1",
            target_quantity="Pin 4 voltage",
            value=8.95,
            unit=MeasurementUnit.V,
        )
        record_observation_and_evaluate(
            session, measurement, verdict, mark_resolved_if_match=True
        )
        self.assertEqual(session.status, SessionStatus.RESOLVED)
        self.assertEqual(session.step, WorkflowStep.VERIFY)
        self.assertEqual(session.resolved_by_verdict_id, verdict.verdict_id)

        # Post-resolution locks: no observations, no hypothesis updates, no status transitions
        with self.assertRaises(StateTransitionError):
            record_observation_and_evaluate(session, measurement, verdict)
        with self.assertRaises(StateTransitionError):
            apply_hypothesis_proposals(
                session,
                [
                    HypothesisUpdateProposal(
                        hypothesis_id="H1",
                        proposed_status=HypothesisStatus.ELIMINATED,
                        reason="After resolution",
                    )
                ],
                verdict=verdict,
            )
        for target in (
            SessionStatus.INVESTIGATING,
            SessionStatus.PARTIALLY_VERIFIED,
            SessionStatus.UNRESOLVED,
        ):
            with self.assertRaises(StateTransitionError):
                transition_session_status(session, target)

    def test_reject_ai_status_and_fabricated_verdict(self):
        session = _make_session()
        confirm_circuit_model(session, session.detected_circuit)
        issue_test_step(session, _make_test("T1"))

        # Fabricated verdict NOT recorded in session.observations cannot resolve session
        fabricated = ComparisonVerdict(
            verdict_id="vrd_fabricated",
            verdict=VerdictType.MATCH,
            expected_value=9.0,
            expected_unit="V",
            measured_value=9.0,
            measured_unit="V",
            tolerance_abs=0.45,
            tolerance_pct=5.0,
            tolerance_justification="Fabricated",
            within_tolerance=True,
            reasoning="Fabricated",
        )
        with self.assertRaises(StateTransitionError):
            transition_session_status(
                session, SessionStatus.RESOLVED, verdict=fabricated
            )
        self.assertEqual(session.status, SessionStatus.INVESTIGATING)

        # AI attempting to supply a session status is rejected
        with self.assertRaises(StateTransitionError):
            apply_hypothesis_proposals(
                session,
                [
                    HypothesisUpdateProposal(
                        hypothesis_id="H1",
                        proposed_status=HypothesisStatus.SUPPORTED,
                        reason="AI guess",
                    )
                ],
                verdict=fabricated,
                ai_suggested_session_status="Resolved",
            )
        # Ensure atomic rejection: H1 must remain OPEN
        self.assertEqual(session.hypotheses[0].status, HypothesisStatus.OPEN)

    def test_invalid_session_transitions_and_atomic_hypothesis_updates(self):
        session = _make_session()
        confirm_circuit_model(session, session.detected_circuit)
        issue_test_step(session, _make_test("T1"))

        # Unresolved -> Resolved directly is invalid
        transition_session_status(session, SessionStatus.UNRESOLVED)
        verdict = compare_measurement(
            expected_value=9.0,
            expected_unit="V",
            measured_value=9.0,
            measured_unit="V",
            tolerance_pct=5.0,
            tolerance_justification="Supply ±5%",
        )
        with self.assertRaises(StateTransitionError):
            transition_session_status(session, SessionStatus.RESOLVED, verdict=verdict)

        # Unresolved -> Investigating is valid
        transition_session_status(session, SessionStatus.INVESTIGATING)
        self.assertEqual(session.status, SessionStatus.INVESTIGATING)

        # Unknown hypothesis ID or invalid second proposal must not partially mutate H1
        with self.assertRaises(StateTransitionError):
            apply_hypothesis_proposals(
                session,
                [
                    HypothesisUpdateProposal(
                        hypothesis_id="H1",
                        proposed_status=HypothesisStatus.SUPPORTED,
                        reason="Valid first item",
                    ),
                    HypothesisUpdateProposal(
                        hypothesis_id="H_UNKNOWN",
                        proposed_status=HypothesisStatus.ELIMINATED,
                        reason="Invalid second item",
                    ),
                ],
                verdict=verdict,
            )
        self.assertEqual(session.hypotheses[0].status, HypothesisStatus.OPEN)

        # Eliminate H1, then disallow ELIMINATED -> SUPPORTED
        apply_hypothesis_proposals(
            session,
            [
                HypothesisUpdateProposal(
                    hypothesis_id="H1",
                    proposed_status=HypothesisStatus.ELIMINATED,
                    reason="Pin 4 verified 9.0 V",
                )
            ],
            verdict=verdict,
        )
        self.assertEqual(session.hypotheses[0].status, HypothesisStatus.ELIMINATED)
        with self.assertRaises(StateTransitionError):
            apply_hypothesis_proposals(
                session,
                [
                    HypothesisUpdateProposal(
                        hypothesis_id="H1",
                        proposed_status=HypothesisStatus.SUPPORTED,
                        reason="Invalid jump",
                    )
                ],
                verdict=verdict,
            )

    def test_register_initial_hypotheses_advance_step_and_repeat_controls(self):
        session = DiagnosticSession(
            session_id="sess_reg_123456",
            problem_description="555 not oscillating",
            detected_circuit=CircuitModel(topology="NE555 astable", variant="NE555"),
        )
        h1 = Hypothesis(
            id="H1",
            title="Reset low",
            evidence_summary="Pin 4 unclear",
            status=HypothesisStatus.OPEN,
        )
        with self.assertRaises(StateTransitionError):
            register_initial_hypotheses(session, [h1])

        confirm_circuit_model(session, session.detected_circuit)
        register_initial_hypotheses(session, [h1])
        self.assertEqual(len(session.hypotheses), 1)
        with self.assertRaises(StateTransitionError):
            register_initial_hypotheses(session, [h1])

        with self.assertRaises(StateTransitionError):
            advance_workflow_step(session, WorkflowStep.VERIFY)

        append_diagnostic_log(session, WorkflowStep.INVESTIGATE, "Initial log", ClaimTag.OBSERVED)
        self.assertGreaterEqual(len(session.diagnostic_log), 2)

        t1 = _make_test("T1")
        issue_test_step(session, t1)
        t1.completed = True

        # Repeating same objective/test_point without allow_repeat & repeat_reason is blocked
        t_dup_obj = _make_test("T2")
        with self.assertRaises(StateTransitionError):
            issue_test_step(session, t_dup_obj)

        t_repeat = _make_test("T2")
        t_repeat.repeat_reason = "Re-check after reseating jumper"
        issue_test_step(session, t_repeat, allow_repeat=True)
        self.assertEqual(len(session.tests), 2)


if __name__ == "__main__":
    unittest.main()
