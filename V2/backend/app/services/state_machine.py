from typing import Optional

from app.models.circuit import CircuitModel, ClaimTag
from app.models.hypothesis import HypothesisStatus, HypothesisUpdateProposal
from app.models.observation import ComparisonVerdict, MeasurementInput, VerdictType
from app.models.session import (
    DiagnosticLogEntry,
    DiagnosticSession,
    ObservationRecord,
    SessionStatus,
    TestStep,
    WorkflowStep,
)

ALLOWED_SESSION_TRANSITIONS: dict[SessionStatus, set[SessionStatus]] = {
    SessionStatus.INVESTIGATING: {
        SessionStatus.PARTIALLY_VERIFIED,
        SessionStatus.RESOLVED,
        SessionStatus.UNRESOLVED,
    },
    SessionStatus.PARTIALLY_VERIFIED: {
        SessionStatus.INVESTIGATING,
        SessionStatus.RESOLVED,
        SessionStatus.UNRESOLVED,
    },
    SessionStatus.RESOLVED: set(),
    SessionStatus.UNRESOLVED: {
        SessionStatus.INVESTIGATING,
    },
}

ALLOWED_HYPOTHESIS_TRANSITIONS: dict[HypothesisStatus, set[HypothesisStatus]] = {
    HypothesisStatus.OPEN: {
        HypothesisStatus.SUPPORTED,
        HypothesisStatus.WEAKENED,
        HypothesisStatus.ELIMINATED,
    },
    HypothesisStatus.WEAKENED: {
        HypothesisStatus.OPEN,
        HypothesisStatus.SUPPORTED,
        HypothesisStatus.ELIMINATED,
    },
    HypothesisStatus.SUPPORTED: {
        HypothesisStatus.WEAKENED,
        HypothesisStatus.ELIMINATED,
    },
    HypothesisStatus.ELIMINATED: {
        HypothesisStatus.ELIMINATED,
    },
}


class StateTransitionError(ValueError):
    """Raised when an invalid or unauthorized state transition is attempted."""


def confirm_circuit_model(
    session: DiagnosticSession,
    confirmed_model: CircuitModel,
) -> DiagnosticSession:
    """Confirm or correct the detected circuit model before issuing any test."""
    if session.status == SessionStatus.RESOLVED:
        raise StateTransitionError("Cannot modify a resolved session.")

    confirmed = confirmed_model.model_copy(update={"confirmed_by_student": True})
    session.confirmed_circuit = confirmed
    session.step = WorkflowStep.INVESTIGATE
    session.diagnostic_log.append(
        DiagnosticLogEntry(
            step=WorkflowStep.OBSERVE,
            message=f"Student confirmed circuit model ({confirmed.topology}, {confirmed.variant}).",
            tag=ClaimTag.OBSERVED,
        )
    )
    return session


def register_initial_hypotheses(
    session: DiagnosticSession,
    hypotheses: list,
) -> DiagnosticSession:
    """Register initial validated hypotheses atomically after circuit confirmation."""
    if session.confirmed_circuit is None or not session.confirmed_circuit.confirmed_by_student:
        raise StateTransitionError(
            "Cannot register hypotheses before the student confirms the circuit model."
        )
    if session.status == SessionStatus.RESOLVED:
        raise StateTransitionError("Cannot register hypotheses on a Resolved session.")
    if not hypotheses:
        raise StateTransitionError("At least one hypothesis is required.")

    existing_ids = {h.id for h in session.hypotheses}
    new_ids: set[str] = set()
    for hyp in hypotheses:
        if hyp.id in existing_ids or hyp.id in new_ids:
            raise StateTransitionError(f"Duplicate hypothesis_id: {hyp.id}")
        new_ids.add(hyp.id)

    session.hypotheses.extend(hypotheses)
    session.step = WorkflowStep.INVESTIGATE
    return session


def issue_test_step(
    session: DiagnosticSession,
    test: TestStep,
    allow_repeat: bool = False,
) -> DiagnosticSession:
    """Add a diagnostic test only after the student has confirmed the circuit model."""
    if session.confirmed_circuit is None or not session.confirmed_circuit.confirmed_by_student:
        raise StateTransitionError(
            "Cannot issue diagnostic tests until the student confirms the circuit model."
        )
    if session.status == SessionStatus.RESOLVED:
        raise StateTransitionError("Cannot issue tests on a resolved session.")
    if any(existing.test_id == test.test_id for existing in session.tests):
        raise StateTransitionError(f"Duplicate test_id: {test.test_id}")

    # Prevent repeating completed tests unless explicitly permitted with a reason
    norm_point = test.test_point.strip().lower()
    norm_obj = test.objective.strip().lower()
    for existing in session.tests:
        if (
            existing.completed
            and existing.test_point.strip().lower() == norm_point
            and existing.objective.strip().lower() == norm_obj
        ):
            if not allow_repeat or not (test.repeat_reason and test.repeat_reason.strip()):
                raise StateTransitionError(
                    f"Repeated test at '{test.test_point}' for '{test.objective}' "
                    "is not permitted without an explicit repeat_reason."
                )

    session.tests.append(test)
    session.step = WorkflowStep.TEST
    return session


def advance_workflow_step(
    session: DiagnosticSession,
    target_step: WorkflowStep,
) -> DiagnosticSession:
    """Controlled workflow step progression."""
    if target_step == WorkflowStep.VERIFY and session.status != SessionStatus.RESOLVED:
        raise StateTransitionError(
            "Cannot enter VERIFY step unless session status is Resolved."
        )
    session.step = target_step
    return session


def append_diagnostic_log(
    session: DiagnosticSession,
    step: WorkflowStep,
    message: str,
    tag: ClaimTag = ClaimTag.ASSUMED,
) -> DiagnosticSession:
    """Append a structured diagnostic evidence log entry."""
    session.diagnostic_log.append(
        DiagnosticLogEntry(step=step, message=message[:1000], tag=tag)
    )
    return session


def transition_session_status(
    session: DiagnosticSession,
    target_status: SessionStatus,
    verdict: Optional[ComparisonVerdict] = None,
) -> DiagnosticSession:
    """Enforce deterministic backend-only session status transitions.

    No caller-supplied trust flag is accepted; RESOLVED requires a verified MATCH
    verdict that is already recorded in session.observations.
    """
    if target_status == session.status:
        return session

    if target_status not in ALLOWED_SESSION_TRANSITIONS[session.status]:
        raise StateTransitionError(
            f"Invalid session transition: {session.status.value} -> {target_status.value}."
        )

    if target_status == SessionStatus.RESOLVED:
        if verdict is None:
            raise StateTransitionError(
                "Session cannot be marked Resolved without a deterministic ComparisonVerdict."
            )
        if verdict.verdict != VerdictType.MATCH or not verdict.within_tolerance:
            raise StateTransitionError(
                f"Session cannot be marked Resolved on verdict {verdict.verdict.value}."
            )
        if (
            verdict.expected_value is None
            or verdict.measured_value is None
            or not verdict.tolerance_justification
        ):
            raise StateTransitionError(
                "Session cannot be marked Resolved without valid expected, measured, and justified tolerance."
            )
        if not any(
            obs.verdict.verdict_id == verdict.verdict_id and obs.verdict == verdict
            for obs in session.observations
        ):
            raise StateTransitionError(
                "Session cannot be marked Resolved using an unrecorded or fabricated verdict."
            )
        session.resolved_by_verdict_id = verdict.verdict_id
        session.step = WorkflowStep.VERIFY

    session.status = target_status
    return session


def apply_hypothesis_proposals(
    session: DiagnosticSession,
    proposals: list[HypothesisUpdateProposal],
    verdict: ComparisonVerdict,
    ai_suggested_session_status: Optional[str] = None,
) -> DiagnosticSession:
    """Validate AI-proposed hypothesis updates atomically against deterministic rules.

    Any attempt by AI output to supply a session status is rejected before mutating state.
    """
    if ai_suggested_session_status is not None:
        raise StateTransitionError(
            f"AI output cannot set session status ({ai_suggested_session_status!r}); "
            "only backend deterministic transitions may alter session status."
        )
    if session.status == SessionStatus.RESOLVED:
        raise StateTransitionError("Cannot update hypotheses on a Resolved session.")
    if session.confirmed_circuit is None or not session.confirmed_circuit.confirmed_by_student:
        raise StateTransitionError(
            "Cannot update hypotheses before the circuit model is confirmed."
        )

    hyp_map = {h.id: h for h in session.hypotheses}
    validated_updates: list[tuple[str, HypothesisStatus, str]] = []

    for prop in proposals:
        if prop.hypothesis_id not in hyp_map:
            raise StateTransitionError(f"Unknown hypothesis_id: {prop.hypothesis_id}")

        hyp = hyp_map[prop.hypothesis_id]
        if prop.proposed_status == hyp.status:
            continue

        if prop.proposed_status not in ALLOWED_HYPOTHESIS_TRANSITIONS[hyp.status]:
            raise StateTransitionError(
                f"Invalid hypothesis transition for {hyp.id}: "
                f"{hyp.status.value} -> {prop.proposed_status.value}."
            )

        if (
            verdict.verdict == VerdictType.INCONCLUSIVE
            and prop.proposed_status == HypothesisStatus.ELIMINATED
        ):
            raise StateTransitionError(
                f"Cannot eliminate hypothesis {hyp.id} based on an INCONCLUSIVE verdict."
            )

        validated_updates.append((prop.hypothesis_id, prop.proposed_status, prop.reason))

    # Apply atomically only after all proposals pass validation
    for hyp_id, new_status, reason in validated_updates:
        hyp_map[hyp_id].status = new_status
        hyp_map[hyp_id].rationale = reason

    return session


def record_observation_and_evaluate(
    session: DiagnosticSession,
    measurement: MeasurementInput,
    verdict: ComparisonVerdict,
    mark_resolved_if_match: bool = False,
) -> DiagnosticSession:
    """Record a measurement + deterministic verdict and update session state atomically."""
    if session.confirmed_circuit is None or not session.confirmed_circuit.confirmed_by_student:
        raise StateTransitionError(
            "Cannot record observations before the circuit model is confirmed."
        )
    if session.status == SessionStatus.RESOLVED:
        raise StateTransitionError("Session is already Resolved.")

    matching_test = next(
        (t for t in session.tests if t.test_id == measurement.test_id), None
    )
    if matching_test is None:
        raise StateTransitionError(
            f"Unknown test_id {measurement.test_id!r}; measurement must reference an issued test."
        )

    matching_test.completed = True
    session.observations.append(
        ObservationRecord(measurement=measurement, verdict=verdict)
    )
    session.step = WorkflowStep.ANALYSE
    session.diagnostic_log.append(
        DiagnosticLogEntry(
            step=WorkflowStep.ANALYSE,
            message=f"Test {measurement.test_id}: {verdict.verdict.value} — {verdict.reasoning}",
            tag=ClaimTag.OBSERVED,
        )
    )

    if verdict.verdict == VerdictType.MATCH and mark_resolved_if_match:
        transition_session_status(session, SessionStatus.RESOLVED, verdict=verdict)
    elif verdict.verdict == VerdictType.MATCH and session.status == SessionStatus.INVESTIGATING:
        transition_session_status(
            session, SessionStatus.PARTIALLY_VERIFIED, verdict=verdict
        )

    return session
