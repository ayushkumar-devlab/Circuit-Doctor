from datetime import datetime
from typing import Optional, Union
from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.models.circuit import CircuitConnection, CircuitModel, ComponentSpec
from app.models.hypothesis import Hypothesis
from app.models.knowledge import AgentToolCallRecord, Citation
from app.models.observation import ComparisonVerdict, MeasurementUnit
from app.models.session import (
    DiagnosticLogEntry,
    ObservationRecord,
    SessionStatus,
    TestStep,
    WorkflowStep,
)


class HealthResponse(BaseModel):
    """Health check response."""

    status: str = "ok"
    service: str = "Circuit Doc API"
    session_store: str


class ErrorResponse(BaseModel):
    """Consistent, safe API error payload."""

    error: str
    detail: str
    session_id: Optional[str] = None


class CreateSessionResponse(BaseModel):
    """Response for POST /api/sessions."""

    session_id: str
    status: SessionStatus
    workflow_step: WorkflowStep
    circuit_model: CircuitModel
    missing_information: list[str]
    confirmation_required: bool = True


class ConfirmSessionRequest(BaseModel):
    """Request for POST /api/sessions/{session_id}/confirm."""

    circuit_model: CircuitModel
    manual_only: bool = False


class ManualCircuitRequest(BaseModel):
    """Request for POST /api/sessions/{session_id}/manual-circuit."""

    circuit_model: CircuitModel


class ConfirmSessionResponse(BaseModel):
    """Response for POST /api/sessions/{session_id}/confirm."""

    session_id: str
    status: SessionStatus
    workflow_step: WorkflowStep
    circuit_model: CircuitModel
    hypotheses: list[Hypothesis]
    first_test: TestStep


class ObservationRequest(BaseModel):
    """Client-submitted measurement; never accepts expected values or tolerances."""

    test_id: str = Field(..., min_length=1, max_length=32)
    measured_value: Optional[Union[float, str]] = None
    unit: MeasurementUnit
    notes: str = Field(default="", max_length=1000)
    instrument: Optional[str] = Field(default=None, max_length=64)
    instrument_accuracy_pct: Optional[float] = Field(default=None, ge=0.0, le=50.0)
    instrument_resolution: Optional[float] = Field(default=None, ge=0.0)
    instrument_full_scale: Optional[float] = Field(default=None, gt=0.0)


class ObservationResponse(BaseModel):
    """Response for POST /api/sessions/{session_id}/observations."""

    session_id: str
    status: SessionStatus
    workflow_step: WorkflowStep
    observation: ObservationRecord
    verdict: ComparisonVerdict
    hypotheses: list[Hypothesis]
    next_test: Optional[TestStep] = None
    ai_followup_error: Optional[str] = None


class SoftwareAnalysisResult(BaseModel):
    """Theoretical software-only calculation from confirmed component values (never a bench measurement)."""

    supported: bool
    circuit_family: str
    source_label: str = "CALCULATED"
    frequency_hz: Optional[float] = None
    period_s: Optional[float] = None
    t_high_s: Optional[float] = None
    t_low_s: Optional[float] = None
    output_waveform_duty_cycle: Optional[float] = None
    output_driver_duty_cycle: Optional[float] = None
    frequency_min_hz: Optional[float] = None
    frequency_max_hz: Optional[float] = None
    tolerance_justification: Optional[str] = None
    datasheet_reference: Optional[str] = None
    notes: str


class SessionDetailResponse(BaseModel):
    """Response for GET /api/sessions/{session_id}."""

    session_id: str
    problem_description: str
    status: SessionStatus
    workflow_step: WorkflowStep
    detected_circuit: CircuitModel
    confirmed_circuit: Optional[CircuitModel] = None
    hypotheses: list[Hypothesis]
    tests: list[TestStep]
    observations: list[ObservationRecord]
    evidence_log: list[DiagnosticLogEntry]
    missing_information: list[str]
    diagnostic_mode: str = "ai"
    circuit_source: str = "ai_perceived"
    software_analysis: Optional[SoftwareAnalysisResult] = None


class AgentAskRequest(BaseModel):
    """Request for POST /api/v2/sessions/{session_id}/agent/ask."""

    model_config = ConfigDict(extra="forbid")

    question: str = Field(..., min_length=1, max_length=1000)

    @field_validator("question")
    @classmethod
    def _validate_question_non_blank(cls, value: str) -> str:
        clean = value.strip()
        if not clean:
            raise ValueError("Question cannot be blank.")
        return clean


class AgentAskResponse(BaseModel):
    """Response for POST /api/v2/sessions/{session_id}/agent/ask."""

    session_id: str
    answer: str
    citations: list[Citation] = Field(default_factory=list)
    tool_calls: list[AgentToolCallRecord] = Field(default_factory=list)
    round_trips: int = Field(default=0, ge=0)
    needs_clarification: bool = False
    fallback_used: bool = False
    unavailable_reason: Optional[str] = None
    software_analysis: Optional[SoftwareAnalysisResult] = None
    created_at: datetime
    updated_at: datetime


class ReportMeasurementEntry(BaseModel):
    """Structured measurement summary for the final report."""

    test_id: str
    target_quantity: str
    expected_value: Optional[Union[float, str]] = None
    expected_unit: Optional[str] = None
    measured_value: Optional[Union[float, str]] = None
    measured_unit: Optional[str] = None
    tolerance_abs: Optional[float] = None
    tolerance_pct: Optional[float] = None
    tolerance_justification: Optional[str] = None
    verdict: str
    reasoning: str
    recorded_at: datetime


class SessionReportResponse(BaseModel):
    """Structured final diagnostic report for GET /api/sessions/{session_id}/report."""

    session_id: str
    created_at: datetime
    updated_at: datetime
    problem_description: str
    confirmed_circuit: Optional[CircuitModel] = None
    components: list[ComponentSpec]
    connections: list[CircuitConnection]
    hypothesis_history: list[Hypothesis]
    tests_performed: list[TestStep]
    measurements: list[ReportMeasurementEntry]
    unresolved_issues: list[str]
    missing_information: list[str]
    final_status: SessionStatus
    verified: bool
    resolved_by_verdict_id: Optional[str] = None
    diagnostic_mode: str = "ai"
    circuit_source: str = "ai_perceived"
    software_analysis: Optional[SoftwareAnalysisResult] = None


class AgentAskRequest(BaseModel):
    """Request for POST /api/v2/sessions/{session_id}/agent/ask."""

    model_config = ConfigDict(extra="forbid")

    question: str = Field(..., min_length=1, max_length=1000)

    @field_validator("question")
    @classmethod
    def _validate_question_non_blank(cls, value: str) -> str:
        clean = value.strip()
        if not clean:
            raise ValueError("Question cannot be blank.")
        return clean


class AgentAskResponse(BaseModel):
    """Response for POST /api/v2/sessions/{session_id}/agent/ask."""

    session_id: str
    answer: str
    citations: list[Citation] = Field(default_factory=list)
    tool_calls: list[AgentToolCallRecord] = Field(default_factory=list)
    round_trips: int = Field(default=0, ge=0)
    needs_clarification: bool = False
    fallback_used: bool = False
    unavailable_reason: Optional[str] = None
