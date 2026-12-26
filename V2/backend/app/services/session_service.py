import json
from typing import Optional

from app.core.config import Settings
from app.models.api import (
    ConfirmSessionResponse,
    CreateSessionResponse,
    ObservationRequest,
    ObservationResponse,
    ReportMeasurementEntry,
    SessionDetailResponse,
    SessionReportResponse,
)
from app.models.circuit import (
    CircuitConnection,
    CircuitModel,
    ClaimTag,
    ComponentSpec,
)
from app.models.hypothesis import HypothesisStatus
from app.models.observation import MeasurementInput, VerdictType
from app.models.session import (
    DiagnosticLogEntry,
    DiagnosticSession,
    SessionStatus,
    TestStep,
    WorkflowStep,
)
from app.reference_packs.ne555_astable import validate_ne555_astable_connections
from app.services.analyser import (
    are_measurement_units_compatible,
    compare_measurement,
)
from app.services.ai_usage import (
    AIProviderUnavailableError,
    AIQuotaExceededError,
    AIRateLimitError,
    AIUsageStoreUnavailableError,
    AIUsageTracker,
    UsageTracker,
    scoped_usage_user,
)
from app.services.diagnostic_service import (
    DiagnosticService,
    DiagnosticValidationError,
)
from app.services.deterministic_diagnosis import (
    compute_software_analysis,
    generate_deterministic_followup_diagnosis,
    generate_deterministic_initial_diagnosis,
    validate_manual_circuit,
)
from app.services.gemini_service import (
    GeminiService,
    GeminiServiceError,
)
from app.services.image_service import preprocess_circuit_image
from app.services.session_store import (
    SessionNotFoundError,
    SessionStore,
    generate_session_id,
)
from app.services.state_machine import (
    StateTransitionError,
    append_diagnostic_log,
    apply_hypothesis_proposals,
    confirm_circuit_model,
    issue_test_step,
    record_observation_and_evaluate,
    register_initial_hypotheses,
)


class BadRequestError(ValueError):
    """Raised when client input fails validation."""


class ConflictError(RuntimeError):
    """Raised on invalid state for an operation (e.g., already confirmed/resolved)."""


class RecoverablePerceptionError(GeminiServiceError):
    """Raised when initial perception fails after session & quota persistence."""

    def __init__(self, *, session_id: str, cause: Exception) -> None:
        super().__init__(str(cause))
        self.session_id = session_id
        self.cause = cause


class SessionService:
    """Application-layer orchestration across perception, state machine, analyser, and store."""

    def __init__(
        self,
        *,
        settings: Settings,
        store: SessionStore,
        gemini_service: GeminiService,
        diagnostic_service: DiagnosticService,
        usage_tracker: Optional[UsageTracker] = None,
    ) -> None:
        self._settings = settings
        self._store = store
        self._gemini = gemini_service
        self._diagnostic = diagnostic_service
        self._usage_tracker = usage_tracker or AIUsageTracker(
            max_daily_requests=settings.max_daily_ai_requests
        )

    def _reserve_session_ai_quota(
        self,
        session: DiagnosticSession,
        *,
        is_followup: bool,
    ) -> DiagnosticSession:
        """Check and persist session AI quota consumption before invoking any provider."""
        if session.ai_request_count >= self._settings.max_ai_requests_per_session:
            raise AIQuotaExceededError(
                f"Session AI request limit ({self._settings.max_ai_requests_per_session}) reached."
            )
        if is_followup and (
            session.ai_followup_count >= self._settings.max_followup_ai_requests_per_session
        ):
            raise AIQuotaExceededError(
                "Session follow-up AI request limit "
                f"({self._settings.max_followup_ai_requests_per_session}) reached."
            )

        session.ai_request_count += 1
        if is_followup:
            session.ai_followup_count += 1
        return self._store.update(session, expected_version=session.version)

    def _authorize_session(
        self, session: DiagnosticSession, actor_id: Optional[str]
    ) -> None:
        clean_actor = (actor_id or "").strip()
        clean_owner = (session.owner_id or "").strip()
        if not clean_actor or not clean_owner or clean_owner != clean_actor:
            # Return 404 without leaking session existence or cross-owner ownership.
            raise SessionNotFoundError("Session not found.")

    def create_demo_session(
        self,
        *,
        owner_id: Optional[str] = None,
    ) -> SessionDetailResponse:
        """Create a deterministic NE555 astable demo session without calling AI or consuming quota."""
        clean_owner = (owner_id or "").strip()
        if not clean_owner:
            raise SessionNotFoundError("Session not found.")
        demo_circuit = CircuitModel(
            topology="NE555 astable",
            variant="NE555",
            vcc_volts=5.0,
            vcc_tolerance_pct=5.0,
            components=[
                ComponentSpec(name="NE555", kind="timer IC", confidence=1.0, tag=ClaimTag.STUDENT_ENTERED),
                ComponentSpec(
                    name="R1", kind="resistor", value=10.0, unit="kOhm",
                    tolerance_pct=5.0, confidence=1.0, tag=ClaimTag.STUDENT_ENTERED,
                ),
                ComponentSpec(
                    name="R2", kind="resistor", value=47.0, unit="kOhm",
                    tolerance_pct=5.0, confidence=1.0, tag=ClaimTag.STUDENT_ENTERED,
                ),
                ComponentSpec(
                    name="C1", kind="capacitor", value=10.0, unit="uF",
                    tolerance_pct=10.0, confidence=1.0, tag=ClaimTag.STUDENT_ENTERED,
                ),
                ComponentSpec(
                    name="C2", kind="capacitor", value=10.0, unit="nF",
                    tolerance_pct=10.0, confidence=1.0, tag=ClaimTag.STUDENT_ENTERED,
                ),
            ],
            connections=[
                CircuitConnection(from_node="NE555.pin_8", to_node="VCC", tag=ClaimTag.STUDENT_ENTERED),
                CircuitConnection(from_node="NE555.pin_4", to_node="VCC", tag=ClaimTag.STUDENT_ENTERED),
                CircuitConnection(from_node="NE555.pin_1", to_node="GND", tag=ClaimTag.STUDENT_ENTERED),
                CircuitConnection(from_node="R1.terminal_1", to_node="VCC", tag=ClaimTag.STUDENT_ENTERED),
                CircuitConnection(from_node="R1.terminal_2", to_node="NE555.pin_7", tag=ClaimTag.STUDENT_ENTERED),
                CircuitConnection(from_node="NE555.pin_2", to_node="NE555.pin_6", tag=ClaimTag.STUDENT_ENTERED),
                CircuitConnection(from_node="R2.terminal_1", to_node="NE555.pin_7", tag=ClaimTag.STUDENT_ENTERED),
                CircuitConnection(from_node="R2.terminal_2", to_node="NE555.pin_6", tag=ClaimTag.STUDENT_ENTERED),
                CircuitConnection(from_node="C1.pos", to_node="NE555.pin_6", tag=ClaimTag.STUDENT_ENTERED),
                CircuitConnection(from_node="C1.neg", to_node="GND", tag=ClaimTag.STUDENT_ENTERED),
                CircuitConnection(from_node="NE555.pin_5", to_node="C2.terminal_1", tag=ClaimTag.STUDENT_ENTERED),
                CircuitConnection(from_node="C2.terminal_2", to_node="GND", tag=ClaimTag.STUDENT_ENTERED),
            ],
            missing_info=[],
            confirmed_by_student=False,
        )
        session = DiagnosticSession(
            session_id=generate_session_id(),
            owner_id=clean_owner,
            problem_description=(
                "Prepared NE555 astable timer example (5 V, R1=10 kΩ, R2=47 kΩ, C1=10 µF, C2=10 nF)"
            ),
            status=SessionStatus.INVESTIGATING,
            step=WorkflowStep.OBSERVE,
            detected_circuit=demo_circuit,
            confirmed_circuit=None,
            perception_state="demo",
            initial_diagnosis_state="pending",
            diagnostic_mode="manual_only",
            circuit_source="demo_example",
            ai_request_count=0,
            diagnostic_log=[
                DiagnosticLogEntry(
                    step=WorkflowStep.OBSERVE,
                    message=(
                        "Loaded prepared NE555 astable example in Demo Mode "
                        "(no live AI calls, zero AI quota consumed)."
                    ),
                    tag=ClaimTag.STUDENT_ENTERED,
                )
            ],
        )
        stored = self._store.create(session)
        return self.get_session(stored.session_id, owner_id=clean_owner)

    def create_session(
        self,
        *,
        raw_image_bytes: bytes,
        problem: str,
        specs_raw: Optional[str] = None,
        owner_id: Optional[str] = None,
    ) -> CreateSessionResponse:
        clean_problem = (problem or "").strip()
        clean_owner = (owner_id or "").strip()
        if not clean_owner:
            raise BadRequestError("A verified owner identity is required.")
        if not clean_problem:
            raise BadRequestError("Problem description is required.")
        if len(clean_problem) > self._settings.max_problem_length:
            raise BadRequestError(
                f"Problem description exceeds {self._settings.max_problem_length} characters."
            )

        parsed_specs: Optional[dict] = None
        if specs_raw is not None and specs_raw.strip():
            if len(specs_raw.encode("utf-8")) > self._settings.max_specs_bytes:
                raise BadRequestError("Optional specs payload exceeds maximum size.")
            try:
                loaded = json.loads(specs_raw)
            except json.JSONDecodeError as exc:
                raise BadRequestError(f"Invalid JSON in specs: {exc}") from exc
            if not isinstance(loaded, dict):
                raise BadRequestError("Specs must be a JSON object.")
            parsed_specs = loaded

        preprocessed = preprocess_circuit_image(
            raw_image_bytes,
            max_bytes=self._settings.max_image_bytes,
            max_pixels=getattr(self._settings, "max_image_pixels", 4_000_000),
            max_dimension=getattr(self._settings, "max_image_dimension", 4096),
        )

        if self._settings.max_ai_requests_per_session < 1:
            raise AIQuotaExceededError(
                f"Session AI request limit ({self._settings.max_ai_requests_per_session}) reached."
            )

        # Persist initial session & quota reservation before calling external AI provider
        pending_circuit = CircuitModel(
            topology="Pending perception",
            variant="Unknown",
            confirmed_by_student=False,
        )
        specs_serialized = json.dumps(parsed_specs) if parsed_specs is not None else None
        session = DiagnosticSession(
            session_id=generate_session_id(),
            owner_id=clean_owner,
            problem_description=clean_problem,
            status=SessionStatus.INVESTIGATING,
            step=WorkflowStep.OBSERVE,
            detected_circuit=pending_circuit,
            confirmed_circuit=None,
            specs_json=specs_serialized,
            perception_state="pending",
            initial_diagnosis_state="pending",
            ai_request_count=1,
            diagnostic_log=[
                DiagnosticLogEntry(
                    step=WorkflowStep.OBSERVE,
                    message="Session created; AI perception quota reserved.",
                    tag=ClaimTag.ASSUMED,
                )
            ],
        )
        stored = self._store.create(session)

        with scoped_usage_user(owner_id):
            return self._run_perception_and_update(
                stored=stored,
                preprocessed_bytes=preprocessed.data,
                specs_serialized=specs_serialized,
            )

    def _run_perception_and_update(
        self,
        *,
        stored: DiagnosticSession,
        preprocessed_bytes: bytes,
        specs_serialized: Optional[str],
    ) -> CreateSessionResponse:
        perception_problem = stored.problem_description
        if specs_serialized is not None:
            perception_problem += f"\nStudent-supplied specs JSON: {specs_serialized}"

        try:
            result = self._gemini.perceive_circuit(preprocessed_bytes, perception_problem)
        except (
            AIProviderUnavailableError,
            AIRateLimitError,
            GeminiServiceError,
            AIUsageStoreUnavailableError,
        ) as exc:
            stored.perception_state = "failed"
            self._store.update(stored, expected_version=stored.version)
            raise RecoverablePerceptionError(session_id=stored.session_id, cause=exc) from exc

        # Enforce unconfirmed initial state regardless of anything else
        updates: dict = {"confirmed_by_student": False}
        if specs_serialized is not None:
            try:
                specs_obj = json.loads(specs_serialized)
                if isinstance(specs_obj, dict):
                    if result.circuit_model.variant == "Unknown" and isinstance(specs_obj.get("variant"), str) and specs_obj["variant"].strip():
                        updates["variant"] = specs_obj["variant"].strip()
                    if result.circuit_model.vcc_volts is None and isinstance(specs_obj.get("vcc_volts"), (int, float)) and not isinstance(specs_obj["vcc_volts"], bool):
                        v = float(specs_obj["vcc_volts"])
                        if 0.0 < v <= 50.0:
                            updates["vcc_volts"] = v
            except Exception:
                pass
        detected = result.circuit_model.model_copy(update=updates)
        stored.detected_circuit = detected
        stored.perception_state = "completed"
        stored.diagnostic_log.append(
            DiagnosticLogEntry(
                step=WorkflowStep.OBSERVE,
                message=(
                    f"Circuit perception complete ({detected.topology}); "
                    "awaiting student confirmation."
                ),
                tag=ClaimTag.ASSUMED,
            )
        )
        stored = self._store.update(stored, expected_version=stored.version)

        return CreateSessionResponse(
            session_id=stored.session_id,
            status=stored.status,
            workflow_step=stored.step,
            circuit_model=stored.detected_circuit,
            missing_information=stored.detected_circuit.missing_info,
            confirmation_required=True,
        )

    def retry_perception(
        self,
        *,
        session_id: str,
        raw_image_bytes: bytes,
        owner_id: Optional[str] = None,
    ) -> CreateSessionResponse:
        """Retry initial perception on an existing pending/failed session without creating a duplicate."""
        session = self._store.get(session_id)
        self._authorize_session(session, owner_id)
        if session.status == SessionStatus.RESOLVED:
            raise ConflictError("Session is already Resolved.")
        if (
            session.confirmed_circuit is not None
            or session.perception_state not in ("pending", "failed")
        ):
            raise ConflictError("Session is not awaiting initial perception.")

        preprocessed = preprocess_circuit_image(
            raw_image_bytes,
            max_bytes=self._settings.max_image_bytes,
            max_pixels=getattr(self._settings, "max_image_pixels", 4_000_000),
            max_dimension=getattr(self._settings, "max_image_dimension", 4096),
        )
        session = self._reserve_session_ai_quota(session, is_followup=False)
        with scoped_usage_user(owner_id):
            return self._run_perception_and_update(
                stored=session,
                preprocessed_bytes=preprocessed.data,
                specs_serialized=session.specs_json,
            )

    def submit_manual_circuit(
        self,
        *,
        session_id: str,
        circuit_model: CircuitModel,
        owner_id: Optional[str] = None,
    ) -> CreateSessionResponse:
        """Accept student-entered circuit components and connections without calling AI."""
        session = self._store.get(session_id)
        self._authorize_session(session, owner_id)
        if session.status == SessionStatus.RESOLVED:
            raise ConflictError("Session is already Resolved.")
        if session.confirmed_circuit is not None or session.perception_state == "completed":
            raise ConflictError("Session is not awaiting initial circuit entry.")

        try:
            validated = validate_manual_circuit(circuit_model)
        except ValueError as exc:
            raise BadRequestError(str(exc)) from exc

        session.detected_circuit = validated
        session.perception_state = "manual"
        session.circuit_source = "student_manual"
        session.diagnostic_mode = "manual_only"
        session.diagnostic_log.append(
            DiagnosticLogEntry(
                step=WorkflowStep.OBSERVE,
                message=(
                    f"Student entered circuit manually ({validated.topology}, {validated.variant}; "
                    f"{len(validated.components)} components, {len(validated.connections)} connections)."
                ),
                tag=ClaimTag.STUDENT_ENTERED,
            )
        )
        stored = self._store.update(session, expected_version=session.version)
        return CreateSessionResponse(
            session_id=stored.session_id,
            status=stored.status,
            workflow_step=stored.step,
            circuit_model=stored.detected_circuit,
            missing_information=stored.detected_circuit.missing_info,
            confirmation_required=True,
        )

    def confirm_session(
        self,
        *,
        session_id: str,
        client_circuit_model: CircuitModel,
        manual_only: bool = False,
        owner_id: Optional[str] = None,
    ) -> ConfirmSessionResponse:
        session = self._store.get(session_id)
        self._authorize_session(session, owner_id)
        if session.status == SessionStatus.RESOLVED:
            raise ConflictError("Session is already Resolved.")

        if session.confirmed_circuit is not None:
            if (
                session.initial_diagnosis_state == "completed"
                or session.hypotheses
                or session.tests
            ):
                raise ConflictError("Session circuit model has already been confirmed.")
            # Recovery path: reuse the previously saved confirmed_circuit
        else:
            confirm_circuit_model(session, client_circuit_model)
            # Persist student confirmation before reserving AI quota
            session = self._store.update(session, expected_version=session.version)

        use_manual_only = manual_only or session.diagnostic_mode == "manual_only"
        assert session.confirmed_circuit is not None

        if use_manual_only:
            session.diagnostic_mode = "manual_only"
            hypotheses, first_test, notes = generate_deterministic_initial_diagnosis(
                problem_description=session.problem_description,
                confirmed_circuit=session.confirmed_circuit,
            )
        else:
            # Persist session quota reservation before invoking external AI provider
            session = self._reserve_session_ai_quota(session, is_followup=False)
            try:
                with scoped_usage_user(owner_id):
                    hypotheses, first_test, notes = self._diagnostic.generate_initial_diagnosis(
                        problem_description=session.problem_description,
                        confirmed_circuit=session.confirmed_circuit,
                    )
            except (
                AIProviderUnavailableError,
                AIRateLimitError,
                GeminiServiceError,
                DiagnosticValidationError,
            ):
                session.initial_diagnosis_state = "failed"
                self._store.update(session, expected_version=session.version)
                raise

        register_initial_hypotheses(session, hypotheses)
        issue_test_step(session, first_test)
        session.initial_diagnosis_state = "completed"
        append_diagnostic_log(
            session,
            WorkflowStep.INVESTIGATE,
            f"Initial diagnostic plan: {notes}",
            tag=ClaimTag.ASSUMED,
        )
        session = self._store.update(session, expected_version=session.version)

        return ConfirmSessionResponse(
            session_id=session.session_id,
            status=session.status,
            workflow_step=session.step,
            circuit_model=session.confirmed_circuit,
            hypotheses=session.hypotheses,
            first_test=first_test,
        )

    def submit_observation(
        self,
        *,
        session_id: str,
        req: ObservationRequest,
        owner_id: Optional[str] = None,
    ) -> ObservationResponse:
        session = self._store.get(session_id)
        self._authorize_session(session, owner_id)
        if session.confirmed_circuit is None or not session.confirmed_circuit.confirmed_by_student:
            raise ConflictError(
                "Circuit model must be confirmed before submitting measurements."
            )
        if session.status == SessionStatus.RESOLVED:
            raise ConflictError("Session is already Resolved and cannot accept observations.")

        matching_test = next(
            (t for t in session.tests if t.test_id == req.test_id), None
        )
        if matching_test is None:
            raise BadRequestError(f"Unknown test_id '{req.test_id}' for this session.")
        if matching_test.completed:
            raise ConflictError(f"Test '{req.test_id}' has already been completed.")

        if matching_test.expected_unit is not None and not are_measurement_units_compatible(
            matching_test.expected_unit, req.unit.value
        ):
            raise BadRequestError(
                f"Incompatible measurement unit '{req.unit.value}' for test '{req.test_id}' "
                f"(expected unit compatible with '{matching_test.expected_unit}')."
            )

        expected_value: Optional[float | str] = matching_test.expected_numeric
        if expected_value is None and matching_test.expected_unit in (
            "CONTINUITY",
            "HIGH",
            "LOW",
        ):
            expected_value = (
                matching_test.expected_result_text
                if matching_test.expected_result_text != "Unknown"
                else matching_test.expected_unit
            )

        # Derive expected value & tolerance strictly from trusted backend test/reference data
        verdict = compare_measurement(
            expected_value=expected_value,
            expected_unit=matching_test.expected_unit,
            measured_value=req.measured_value,
            measured_unit=req.unit.value,
            expected_min=matching_test.expected_min,
            expected_max=matching_test.expected_max,
            tolerance_pct=matching_test.tolerance_pct,
            instrument_accuracy_pct=req.instrument_accuracy_pct,
            instrument_full_scale=req.instrument_full_scale,
            instrument_resolution=req.instrument_resolution,
            tolerance_justification=matching_test.tolerance_justification,
        )

        measurement = MeasurementInput(
            test_id=req.test_id,
            target_quantity=matching_test.objective,
            value=req.measured_value,
            unit=req.unit,
            instrument=req.instrument or matching_test.instrument,
            instrument_accuracy_pct=req.instrument_accuracy_pct,
            instrument_full_scale=req.instrument_full_scale,
            instrument_resolution=req.instrument_resolution,
            notes=req.notes,
        )

        # Resolve only on deterministic MATCH for a verification test (e.g. frequency or final check)
        # AND when NE555 astable topology connections are verified (if applicable).
        topology_verified = True
        if (
            session.confirmed_circuit.variant.strip().upper() == "NE555"
            and "astable" in session.confirmed_circuit.topology.strip().lower()
        ):
            topology_verified = validate_ne555_astable_connections(
                session.confirmed_circuit
            ).topology_verified

        is_verification_match = (
            verdict.verdict == VerdictType.MATCH
            and matching_test.expected_unit == "Hz"
            and topology_verified
        )
        record_observation_and_evaluate(
            session,
            measurement,
            verdict,
            mark_resolved_if_match=is_verification_match,
        )
        # Persist deterministic measurement & verdict immediately so AI failures never lose data
        session = self._store.update(session, expected_version=session.version)

        next_test: Optional[TestStep] = None
        ai_followup_error: Optional[str] = None

        if session.status != SessionStatus.RESOLVED:
            if session.diagnostic_mode == "manual_only":
                proposals, proposed_next, notes = generate_deterministic_followup_diagnosis(
                    confirmed_circuit=session.confirmed_circuit,
                    hypotheses=session.hypotheses,
                    existing_tests=session.tests,
                    latest_measurement=measurement,
                    latest_verdict=verdict,
                )
                apply_hypothesis_proposals(session, proposals, verdict=verdict)
                if proposed_next is not None:
                    issue_test_step(
                        session,
                        proposed_next,
                        allow_repeat=bool(proposed_next.repeat_reason),
                    )
                    next_test = proposed_next
                append_diagnostic_log(
                    session,
                    WorkflowStep.ADAPT,
                    notes,
                    tag=ClaimTag.ASSUMED,
                )
                session = self._store.update(session, expected_version=session.version)
            else:
                try:
                    # Persist session quota reservation before invoking external AI provider
                    session = self._reserve_session_ai_quota(session, is_followup=True)

                    with scoped_usage_user(owner_id):
                        proposals, proposed_next, notes = self._diagnostic.generate_followup_diagnosis(
                            problem_description=session.problem_description,
                            confirmed_circuit=session.confirmed_circuit,
                            hypotheses=session.hypotheses,
                            existing_tests=session.tests,
                            latest_measurement=measurement,
                            latest_verdict=verdict,
                        )
                    apply_hypothesis_proposals(session, proposals, verdict=verdict)
                    if proposed_next is not None:
                        issue_test_step(
                            session,
                            proposed_next,
                            allow_repeat=bool(proposed_next.repeat_reason),
                        )
                        next_test = proposed_next
                    append_diagnostic_log(
                        session,
                        WorkflowStep.ADAPT,
                        f"Follow-up reasoning: {notes}",
                        tag=ClaimTag.ASSUMED,
                    )
                    session = self._store.update(session, expected_version=session.version)
                except (
                    AIProviderUnavailableError,
                    AIQuotaExceededError,
                    AIRateLimitError,
                    GeminiServiceError,
                    DiagnosticValidationError,
                    StateTransitionError,
                ) as exc:
                    ai_followup_error = (
                        f"Measurement and verdict were saved, but follow-up reasoning failed: {exc}"
                    )

        latest_obs = session.observations[-1]
        return ObservationResponse(
            session_id=session.session_id,
            status=session.status,
            workflow_step=session.step,
            observation=latest_obs,
            verdict=verdict,
            hypotheses=session.hypotheses,
            next_test=next_test,
            ai_followup_error=ai_followup_error,
        )

    def get_session(
        self, session_id: str, *, owner_id: Optional[str] = None
    ) -> SessionDetailResponse:
        session = self._store.get(session_id)
        self._authorize_session(session, owner_id)
        active_circuit = session.confirmed_circuit or session.detected_circuit
        return SessionDetailResponse(
            session_id=session.session_id,
            problem_description=session.problem_description,
            status=session.status,
            workflow_step=session.step,
            detected_circuit=session.detected_circuit,
            confirmed_circuit=session.confirmed_circuit,
            hypotheses=session.hypotheses,
            tests=session.tests,
            observations=session.observations,
            evidence_log=session.diagnostic_log,
            missing_information=active_circuit.missing_info,
            diagnostic_mode=session.diagnostic_mode,
            circuit_source=session.circuit_source,
            software_analysis=compute_software_analysis(
                active_circuit
                if session.circuit_source == "demo_example"
                else session.confirmed_circuit,
                allow_unconfirmed=(session.circuit_source == "demo_example"),
            ),
            created_at=session.created_at,
            updated_at=session.updated_at,
        )

    def get_report(
        self, session_id: str, *, owner_id: Optional[str] = None
    ) -> SessionReportResponse:
        session = self._store.get(session_id)
        self._authorize_session(session, owner_id)
        active_circuit = session.confirmed_circuit or session.detected_circuit

        measurements = [
            ReportMeasurementEntry(
                test_id=obs.measurement.test_id,
                target_quantity=obs.measurement.target_quantity,
                expected_value=obs.verdict.expected_value,
                expected_unit=obs.verdict.expected_unit,
                measured_value=obs.verdict.measured_value,
                measured_unit=obs.verdict.measured_unit,
                tolerance_abs=obs.verdict.tolerance_abs,
                tolerance_pct=obs.verdict.tolerance_pct,
                tolerance_justification=obs.verdict.tolerance_justification,
                verdict=obs.verdict.verdict.value,
                reasoning=obs.verdict.reasoning,
                recorded_at=obs.recorded_at,
            )
            for obs in session.observations
        ]

        unresolved_issues = [
            f"{h.id}: {h.title} ({h.status.value})"
            for h in session.hypotheses
            if h.status in (HypothesisStatus.OPEN, HypothesisStatus.SUPPORTED)
        ]

        return SessionReportResponse(
            session_id=session.session_id,
            created_at=session.created_at,
            updated_at=session.updated_at,
            problem_description=session.problem_description,
            confirmed_circuit=session.confirmed_circuit,
            components=active_circuit.components,
            connections=active_circuit.connections,
            hypothesis_history=session.hypotheses,
            tests_performed=session.tests,
            measurements=measurements,
            unresolved_issues=unresolved_issues,
            missing_information=active_circuit.missing_info,
            final_status=session.status,
            verified=(
                session.status == SessionStatus.RESOLVED
                and session.resolved_by_verdict_id is not None
            ),
            resolved_by_verdict_id=session.resolved_by_verdict_id,
            diagnostic_mode=session.diagnostic_mode,
            circuit_source=session.circuit_source,
            software_analysis=compute_software_analysis(
                active_circuit
                if session.circuit_source == "demo_example"
                else session.confirmed_circuit,
                allow_unconfirmed=(session.circuit_source == "demo_example"),
            ),
        )
