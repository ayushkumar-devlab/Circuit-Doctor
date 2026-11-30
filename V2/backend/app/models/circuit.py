from enum import Enum
from typing import Optional
from pydantic import BaseModel, Field


class ClaimTag(str, Enum):
    """Evidence tag required on every AI, student, or diagnostic claim."""

    OBSERVED = "OBSERVED"
    STUDENT_ENTERED = "STUDENT_ENTERED"
    ASSUMED = "ASSUMED"


class ComponentSpec(BaseModel):
    """A single electronic component in the detected or confirmed circuit model."""

    name: str = Field(..., min_length=1, max_length=64)
    kind: str = Field(..., min_length=1, max_length=64)
    value: Optional[float] = None
    unit: Optional[str] = None
    tolerance_pct: Optional[float] = Field(default=None, ge=0.0, le=100.0)
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    tag: ClaimTag = ClaimTag.ASSUMED


class CircuitConnection(BaseModel):
    """A connection between two nodes or pins in the circuit."""

    from_node: str = Field(..., min_length=1, max_length=64)
    to_node: str = Field(..., min_length=1, max_length=64)
    tag: ClaimTag = ClaimTag.ASSUMED
    notes: Optional[str] = None


class CircuitModel(BaseModel):
    """Structured circuit representation extracted by AI and confirmed by the student."""

    topology: str = Field(..., min_length=1, max_length=128)
    variant: str = Field(default="NE555", min_length=1, max_length=64)
    vcc_volts: Optional[float] = Field(default=None, gt=0.0, le=50.0)
    vcc_tolerance_pct: Optional[float] = Field(default=None, ge=0.0, lt=100.0)
    components: list[ComponentSpec] = Field(default_factory=list)
    connections: list[CircuitConnection] = Field(default_factory=list)
    missing_info: list[str] = Field(default_factory=list)
    confirmed_by_student: bool = False
