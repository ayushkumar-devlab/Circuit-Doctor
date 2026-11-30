from datetime import datetime, timezone
from enum import Enum
from typing import Optional
from pydantic import BaseModel, Field

from app.models.circuit import CircuitModel, ClaimTag
from app.models.hypothesis import Hypothesis
from app.models.observation import ComparisonVerdict, MeasurementInput


class SessionStatus(str, Enum):
    """Session statuses matching DESIGN.md."""

    INVESTIGATING = "Investigating"
    PARTIALLY_VERIFIED = "Partially verified"
    RESOLVED = "Resolved"
    UNRESOLVED = "Unresolved"


class WorkflowStep(str, Enum):
    """Debugging Lab stepper states matching DESIGN.md."""

    OBSERVE = "OBSERVE"
    INVESTIGATE = "INVESTIGATE"
    TEST = "TEST"
    ANALYSE = "ANALYSE"
    ADAPT = "ADAPT"
    VERIFY = "VERIFY"


class TestStep(BaseModel):
    """A single diagnostic test in the Test Planner."""

    test_id: str = Field(..., min_length=1, max_length=32)
    objective: str = Field(..., min_length=1, max_length=300)
    instrument: str = Field(..., min_length=1, max_length=128)
    test_point: str = Field(..., min_length=1, max_length=128)
    procedure: list[str] = Field(default_factory=list)
    expected_result_text: str = Field(default="Unknown")
    expected_numeric: Optional[float] = None
    expected_unit: Optional[str] = None
    expected_min: Optional[float] = None
    expected_max: Optional[float] = None
    tolerance_pct: Optional[float] = None
    tolerance_justification: Optional[str] = None
    safety: str = Field(..., min_length=1, max_length=300)
    investigates_hypothesis_ids: list[str] = Field(default_factory=list)
    repeat_reason: Optional[str] = Field(default=None, max_length=300)
    completed: bool = False


class ObservationRecord(BaseModel):
    """Recorded measurement paired with its deterministic verdict."""

    measurement: MeasurementInput
    verdict: ComparisonVerdict
    recorded_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class DiagnosticLogEntry(BaseModel):
    """Structured diagnostic evidence log entry (not a free-form chat message)."""

    timestamp: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    step: WorkflowStep
    message: str = Field(..., min_length=1, max_length=1000)
    tag: ClaimTag = ClaimTag.OBSERVED


class DiagnosticSession(BaseModel):
    """Complete deterministic session state."""

    session_id: str = Field(..., min_length=8, max_length=128)
    owner_id: Optional[str] = None
    problem_description: str = Field(..., min_length=1, max_length=2000)
    status: SessionStatus = SessionStatus.INVESTIGATING
    step: WorkflowStep = WorkflowStep.OBSERVE
    detected_circuit: CircuitModel
    confirmed_circuit: Optional[CircuitModel] = None
    hypotheses: list[Hypothesis] = Field(default_factory=list)
    tests: list[TestStep] = Field(default_factory=list)
    observations: list[ObservationRecord] = Field(default_factory=list)
    diagnostic_log: list[DiagnosticLogEntry] = Field(default_factory=list)
    resolved_by_verdict_id: Optional[str] = None
    specs_json: Optional[str] = None
    perception_state: str = "pending"
    initial_diagnosis_state: str = "pending"
    diagnostic_mode: str = "ai"
    circuit_source: str = "ai_perceived"
    ai_request_count: int = Field(default=0, ge=0)
    ai_followup_count: int = Field(default=0, ge=0)
    version: int = Field(default=1, ge=1)
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
