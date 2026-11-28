from typing import Optional
from pydantic import BaseModel, Field


class DatasheetReference(BaseModel):
    """Provenance metadata for a datasheet-verified reference pack."""

    title: str
    manufacturer: str
    document_number: str
    revision: str
    date: str
    sections: list[str]
    page_note: str
    url: str
    variant_scope: str


class PinDefinition(BaseModel):
    """Datasheet-verified IC pin specification."""

    pin_number: int = Field(..., ge=1)
    name: str
    pin_type: str
    description: str


class AstableTimingResult(BaseModel):
    """Deterministic NE555 astable timing output in canonical SI units."""

    ra_ohm: float
    rb_ohm: float
    c_farad: float
    t_high_s: float
    t_low_s: float
    period_s: float
    frequency_hz: float
    output_waveform_duty_cycle: float
    output_driver_duty_cycle: float
    frequency_min_hz: Optional[float] = None
    frequency_max_hz: Optional[float] = None
    tolerance_justification: Optional[str] = None
    reference: DatasheetReference
