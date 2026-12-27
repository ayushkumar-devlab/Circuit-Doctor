from typing import Any, Optional, Union

from google.genai import types
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.models.circuit import CircuitModel
from app.models.knowledge import Citation, KnowledgeSourceType
from app.models.session import DiagnosticSession
from app.reference_packs.ne555_astable import (
    NE555_DATASHEET_REF,
    NE555_LIMITS,
    calculate_ne555_astable,
    expected_pin_voltage_astable,
    validate_ne555_astable_connections,
)
from app.services.analyser import compare_measurement
from app.services.rag_service import RAGService
from app.services.session_store import SessionNotFoundError, SessionStore


class AgentToolError(ValueError):
    """Raised when an agent tool name or argument fails validation."""


class _SearchKnowledgeArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: str = Field(..., min_length=1, max_length=400)
    component_family: Optional[str] = Field(default=None, max_length=64)
    top_k: int = Field(default=4, ge=1, le=8)


class _AnalyzeCircuitArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    session_id: str = Field(..., min_length=8, max_length=128)


class _Calculate555TimingArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    r1_ohm: float = Field(..., gt=0)
    r2_ohm: float = Field(..., gt=0)
    c1_farad: float = Field(..., gt=0)
    r1_tol_pct: Optional[float] = Field(default=None, ge=0, lt=100)
    r2_tol_pct: Optional[float] = Field(default=None, ge=0, lt=100)
    c1_tol_pct: Optional[float] = Field(default=None, ge=0, lt=100)


class _CheckPinConnectionsArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    session_id: str = Field(..., min_length=8, max_length=128)


class _CompareObservationArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_value: Union[float, str]
    expected_unit: str = Field(..., min_length=1, max_length=32)
    measured_value: Union[float, str]
    measured_unit: str = Field(..., min_length=1, max_length=32)
    tolerance_pct: Optional[float] = Field(default=None, ge=0, lt=100)
    tolerance_abs: Optional[float] = Field(default=None, ge=0)
    tolerance_justification: Optional[str] = Field(default=None, max_length=300)


ALLOWED_TOOL_NAMES: frozenset[str] = frozenset(
    {
        "search_component_knowledge",
        "analyze_circuit",
        "calculate_555_timing",
        "check_pin_connections",
        "compare_student_observation",
    }
)


def _ne555_structured_citation(section: str) -> Citation:
    return Citation(
        source_type=KnowledgeSourceType.STRUCTURED_REFERENCE,
        doc_id="ne555_slfs022k_ref",
        title=NE555_DATASHEET_REF.title,
        manufacturer=NE555_DATASHEET_REF.manufacturer,
        document_number=NE555_DATASHEET_REF.document_number,
        revision=NE555_DATASHEET_REF.revision,
        page_number=None,
        section=section,
        label=(
            f"[structured_reference] {NE555_DATASHEET_REF.title} "
            f"({NE555_DATASHEET_REF.document_number} {NE555_DATASHEET_REF.revision}) — {section}"
        ),
    )


class AgentToolkit:
    """Allowlisted, Pydantic-validated, read-only toolset for CircuitDiagnosisAgent."""

    def __init__(
        self,
        *,
        session_store: SessionStore,
        rag_service: Optional[RAGService] = None,
    ) -> None:
        self._store = session_store
        self._rag = rag_service

    def get_gemini_tool(self) -> types.Tool:
        """Return Gemini FunctionDeclarations for manual function-calling dispatch."""
        declarations = [
            types.FunctionDeclaration(
                name="search_component_knowledge",
                description=(
                    "Search ingested datasheet and reference pack chunks for component pinouts, "
                    "operating limits, and troubleshooting facts with source citations."
                ),
                parameters_json_schema=_SearchKnowledgeArgs.model_json_schema(),
            ),
            types.FunctionDeclaration(
                name="analyze_circuit",
                description=(
                    "Inspect the current diagnostic session's confirmed or detected circuit, "
                    "components, connections, and missing information."
                ),
                parameters_json_schema=_AnalyzeCircuitArgs.model_json_schema(),
            ),
            types.FunctionDeclaration(
                name="calculate_555_timing",
                description=(
                    "Deterministically calculate NE555 astable frequency, period, HIGH time, "
                    "LOW time, and duty cycle from R1 (ohms), R2 (ohms), and C1 (farads)."
                ),
                parameters_json_schema=_Calculate555TimingArgs.model_json_schema(),
            ),
            types.FunctionDeclaration(
                name="check_pin_connections",
                description=(
                    "Deterministically validate NE555 astable pin connections and expected DC "
                    "pin voltages for the current session's circuit."
                ),
                parameters_json_schema=_CheckPinConnectionsArgs.model_json_schema(),
            ),
            types.FunctionDeclaration(
                name="compare_student_observation",
                description=(
                    "Deterministically compare a student's measured reading against an expected "
                    "reference value and justified tolerance."
                ),
                parameters_json_schema=_CompareObservationArgs.model_json_schema(),
            ),
        ]
        return types.Tool(function_declarations=declarations)

    def _load_authorized_session(
        self,
        requested_session_id: str,
        *,
        authorized_session_id: str,
        owner_id: str,
    ) -> DiagnosticSession:
        clean_actor = (owner_id or "").strip()
        if not clean_actor or requested_session_id.strip() != authorized_session_id:
            raise SessionNotFoundError("Session not found.")
        session = self._store.get(authorized_session_id)
        clean_owner = (session.owner_id or "").strip()
        if not clean_owner or clean_owner != clean_actor:
            raise SessionNotFoundError("Session not found.")
        return session

    @staticmethod
    def _active_circuit(session: DiagnosticSession) -> CircuitModel:
        return session.confirmed_circuit or session.detected_circuit

    def execute_tool(
        self,
        name: str,
        raw_args: Optional[dict[str, Any]],
        *,
        session_id: str,
        owner_id: str,
    ) -> tuple[dict[str, Any], list[Citation]]:
        """Validate tool name and arguments, then execute the read-only Python function."""
        if name not in ALLOWED_TOOL_NAMES:
            raise AgentToolError(f"Tool '{name}' is not allowlisted.")

        args_dict = dict(raw_args or {})
        try:
            if name == "search_component_knowledge":
                parsed = _SearchKnowledgeArgs.model_validate(args_dict)
                return self._run_search_knowledge(parsed)
            if name == "analyze_circuit":
                parsed_ac = _AnalyzeCircuitArgs.model_validate(args_dict)
                return self._run_analyze_circuit(
                    parsed_ac.session_id,
                    authorized_session_id=session_id,
                    owner_id=owner_id,
                )
            if name == "calculate_555_timing":
                parsed_calc = _Calculate555TimingArgs.model_validate(args_dict)
                return self._run_calculate_555_timing(parsed_calc)
            if name == "check_pin_connections":
                parsed_pins = _CheckPinConnectionsArgs.model_validate(args_dict)
                return self._run_check_pin_connections(
                    parsed_pins.session_id,
                    authorized_session_id=session_id,
                    owner_id=owner_id,
                )
            parsed_cmp = _CompareObservationArgs.model_validate(args_dict)
            return self._run_compare_observation(parsed_cmp)
        except ValidationError as exc:
            raise AgentToolError(f"Invalid arguments for '{name}': {exc}") from exc
        except ValueError as exc:
            raise AgentToolError(str(exc)) from exc

    def _run_search_knowledge(
        self, args: _SearchKnowledgeArgs
    ) -> tuple[dict[str, Any], list[Citation]]:
        if self._rag is None:
            return {"available": False, "chunks": [], "reason": "RAG service is not configured."}, []
        if self._rag.store.count_chunks() == 0:
            return {
                "available": False,
                "chunks": [],
                "reason": "Knowledge store is currently empty.",
            }, []
        hits = self._rag.retrieve(
            args.query,
            top_k=args.top_k,
            component_family=args.component_family,
        )
        citations = [h.citation for h in hits]
        return {
            "available": True,
            "chunks": [
                {
                    "chunk_id": h.chunk_id,
                    "score": h.score,
                    "content": h.content,
                    "citation": h.citation.label,
                    "source_type": h.citation.source_type.value,
                    "page_number": h.citation.page_number,
                }
                for h in hits
            ],
        }, citations

    def _run_analyze_circuit(
        self,
        requested_session_id: str,
        *,
        authorized_session_id: str,
        owner_id: str,
    ) -> tuple[dict[str, Any], list[Citation]]:
        session = self._load_authorized_session(
            requested_session_id,
            authorized_session_id=authorized_session_id,
            owner_id=owner_id,
        )
        circuit = self._active_circuit(session)
        return {
            "session_id": session.session_id,
            "status": session.status.value,
            "workflow_step": session.step.value,
            "confirmed_by_student": circuit.confirmed_by_student,
            "topology": circuit.topology,
            "variant": circuit.variant,
            "vcc_volts": circuit.vcc_volts,
            "vcc_tolerance_pct": circuit.vcc_tolerance_pct,
            "components": [c.model_dump(mode="json") for c in circuit.components],
            "connections": [conn.model_dump(mode="json") for conn in circuit.connections],
            "missing_information": list(circuit.missing_info),
        }, []

    def _run_calculate_555_timing(
        self, args: _Calculate555TimingArgs
    ) -> tuple[dict[str, Any], list[Citation]]:
        result = calculate_ne555_astable(
            args.r1_ohm,
            args.r2_ohm,
            args.c1_farad,
            ra_tol_pct=args.r1_tol_pct,
            rb_tol_pct=args.r2_tol_pct,
            c_tol_pct=args.c1_tol_pct,
        )
        citation = _ne555_structured_citation("Section 6.3.2 Astable Operation Timing Formulas")
        return {
            "frequency_hz": result.frequency_hz,
            "period_s": result.period_s,
            "t_high_s": result.t_high_s,
            "t_low_s": result.t_low_s,
            "output_waveform_duty_cycle": result.output_waveform_duty_cycle,
            "frequency_min_hz": result.frequency_min_hz,
            "frequency_max_hz": result.frequency_max_hz,
            "tolerance_justification": result.tolerance_justification,
            "citation": citation.label,
        }, [citation]

    def _run_check_pin_connections(
        self,
        requested_session_id: str,
        *,
        authorized_session_id: str,
        owner_id: str,
    ) -> tuple[dict[str, Any], list[Citation]]:
        session = self._load_authorized_session(
            requested_session_id,
            authorized_session_id=authorized_session_id,
            owner_id=owner_id,
        )
        circuit = self._active_circuit(session)
        validation = validate_ne555_astable_connections(circuit)
        pin_voltages: dict[str, Any] = {}
        if circuit.vcc_volts is not None:
            for pin_num in (1, 4, 5, 8):
                exp_v, note = expected_pin_voltage_astable(
                    pin_num,
                    circuit.vcc_volts,
                    topology=circuit.topology,
                    confirmed_by_student=circuit.confirmed_by_student,
                )
                pin_voltages[str(pin_num)] = {"expected_v": exp_v, "note": note}
        citation = _ne555_structured_citation("Section 4 Pin Configuration & Figure 6-5 Astable Connections")
        return {
            "is_valid_ne555_astable": validation.topology_verified,
            "missing_connections": validation.missing_connections,
            "invalid_connections": validation.incorrect_connections,
            "ambiguous_connections": validation.ambiguous_connections,
            "vcc_within_ne555_limits": (
                NE555_LIMITS.vcc_min_v <= circuit.vcc_volts <= NE555_LIMITS.vcc_max_v
                if circuit.vcc_volts is not None
                else None
            ),
            "expected_dc_pin_voltages": pin_voltages,
            "citation": citation.label,
        }, [citation]

    def _run_compare_observation(
        self, args: _CompareObservationArgs
    ) -> tuple[dict[str, Any], list[Citation]]:
        verdict = compare_measurement(
            expected_value=args.expected_value,
            expected_unit=args.expected_unit,
            measured_value=args.measured_value,
            measured_unit=args.measured_unit,
            tolerance_pct=args.tolerance_pct,
            tolerance_abs=args.tolerance_abs,
            tolerance_justification=args.tolerance_justification,
        )
        return verdict.model_dump(mode="json"), []
