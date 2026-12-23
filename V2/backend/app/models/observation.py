from enum import Enum
from typing import Optional, Union
from pydantic import BaseModel, Field


class MeasurementUnit(str, Enum):
    """Units supported by the Measurement Form in DESIGN.md."""

    V = "V"
    MA = "mA"
    HZ = "Hz"
    OHM = "Ohm"
    KOHM = "kOhm"
    MOHM = "MOhm"
    CONTINUITY = "CONTINUITY"
    HIGH = "HIGH"
    LOW = "LOW"


class VerdictType(str, Enum):
    """Deterministic comparison verdict."""

    MATCH = "MATCH"
    MISMATCH = "MISMATCH"
    INCONCLUSIVE = "INCONCLUSIVE"


class MeasurementInput(BaseModel):
    """Student-submitted measurement for a diagnostic test."""

    test_id: str = Field(..., min_length=1, max_length=32)
    target_quantity: str = Field(..., min_length=1, max_length=64)
    value: Optional[Union[float, str]] = None
    unit: MeasurementUnit
    instrument: Optional[str] = Field(default=None, max_length=64)
    instrument_accuracy_pct: Optional[float] = Field(default=None, ge=0.0, le=50.0)
    instrument_full_scale: Optional[float] = Field(default=None, gt=0.0)
    instrument_resolution: Optional[float] = Field(default=None, ge=0.0)
    notes: str = Field(default="", max_length=1000)


class ComparisonVerdict(BaseModel):
    """Deterministic comparison result with expected, measured, tolerance, and reasoning."""

    verdict_id: str = Field(..., min_length=1, max_length=64)
    verdict: VerdictType
    expected_value: Optional[Union[float, str]] = None
    expected_unit: Optional[str] = None
    measured_value: Optional[Union[float, str]] = None
    measured_unit: Optional[str] = None
    tolerance_abs: Optional[float] = None
    tolerance_pct: Optional[float] = None
    tolerance_justification: Optional[str] = None
    within_tolerance: bool = False
    reasoning: str = Field(..., min_length=1)
