from enum import Enum
from typing import Optional
from pydantic import BaseModel, Field

from app.models.circuit import ClaimTag


class ConnectionVisibility(str, Enum):
    """Visual clarity of a proposed connection in the photograph."""

    CLEARLY_VISIBLE = "clearly_visible"
    AMBIGUOUS = "ambiguous"
    UNVERIFIABLE = "unverifiable"


class DetectedComponent(BaseModel):
    """A component perceived by Gemini from the circuit photograph."""

    component_id: str = Field(..., min_length=1, max_length=32)
    component_type: str = Field(..., min_length=1, max_length=64)
    visible_label: Optional[str] = Field(default=None, max_length=64)
    interpreted_value: Optional[float] = None
    unit: Optional[str] = Field(default=None, max_length=16)
    confidence: float = Field(..., ge=0.0, le=1.0)
    evidence: str = Field(..., min_length=1, max_length=300)
    classification: ClaimTag


class DetectedConnection(BaseModel):
    """A connection perceived by Gemini between two component terminals."""

    source_component_id: str = Field(..., min_length=1, max_length=32)
    source_terminal: str = Field(..., min_length=1, max_length=32)
    destination_component_id: str = Field(..., min_length=1, max_length=32)
    destination_terminal: str = Field(..., min_length=1, max_length=32)
    confidence: float = Field(..., ge=0.0, le=1.0)
    evidence: str = Field(..., min_length=1, max_length=300)
    visibility: ConnectionVisibility
    classification: ClaimTag


class TopologyAssessment(BaseModel):
    """Proposed circuit topology with confidence and alternatives."""

    proposed_type: str = Field(..., min_length=1, max_length=128)
    confidence: float = Field(..., ge=0.0, le=1.0)
    supporting_evidence: str = Field(..., min_length=1, max_length=400)
    alternative_interpretations: list[str] = Field(default_factory=list)


class CircuitPerceptionResponse(BaseModel):
    """Structured Gemini perception output (pre-validation, pre-confirmation)."""

    components: list[DetectedComponent] = Field(default_factory=list)
    connections: list[DetectedConnection] = Field(default_factory=list)
    topology: TopologyAssessment
    missing_information: list[str] = Field(default_factory=list)
    overall_confidence: float = Field(..., ge=0.0, le=1.0)
    overall_confidence_explanation: str = Field(..., min_length=1, max_length=500)
