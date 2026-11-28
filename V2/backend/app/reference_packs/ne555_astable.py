import math
from typing import Optional
from pydantic import BaseModel

from app.reference_packs.base import (
    AstableTimingResult,
    DatasheetReference,
    PinDefinition,
)

NE555_DATASHEET_REF = DatasheetReference(
    title="xx555 Precision Timers",
    manufacturer="Texas Instruments",
    document_number="SLFS022K",
    revision="Rev. K",
    date="March 2026",
    sections=[
        "Section 4: Pin Configuration and Functions (page 3)",
        "Section 6.3.2: Astable Operation (page 12)",
        "Figure 6-5: Circuit for Astable Operation (page 12)",
        "Figure 6-6: Typical Astable Waveforms (page 12)",
    ],
    page_note="TI SLFS022K (Rev. K, March 2026): Section 4 on page 3; Section 6.3.2, Figure 6-5, and Figure 6-6 on page 12.",
    url="https://www.ti.com/lit/ds/symlink/ne555.pdf",
    variant_scope=(
        "NE555 (bipolar timer). Other 555-family variants (e.g., NA555, SA555, "
        "SE555, or CMOS variants such as LMC555/TLC555) do not have identical "
        "electrical limits and must not be assumed interchangeable."
    ),
)

NE555_PINS: dict[int, PinDefinition] = {
    1: PinDefinition(
        pin_number=1,
        name="GND",
        pin_type="Ground",
        description="Ground reference voltage (0 V).",
    ),
    2: PinDefinition(
        pin_number=2,
        name="TRIG",
        pin_type="Input",
        description="Trigger input; starts timing cycle when voltage falls below ~1/3 VCC (tied to THRES in astable mode).",
    ),
    3: PinDefinition(
        pin_number=3,
        name="OUT",
        pin_type="Output",
        description="Timer output; rectangular waveform switching between high (t_H) and low (t_L) states.",
    ),
    4: PinDefinition(
        pin_number=4,
        name="RESET",
        pin_type="Input",
        description="Active-low reset; forces OUT and DISCH low when pulled low. Tie to VCC if unused.",
    ),
    5: PinDefinition(
        pin_number=5,
        name="CONT",
        pin_type="Input / Output",
        description="Control voltage (~2/3 VCC internal divider). Typically bypassed to GND with a 0.01 uF capacitor.",
    ),
    6: PinDefinition(
        pin_number=6,
        name="THRES",
        pin_type="Input",
        description="Threshold input; ends charge interval when voltage exceeds ~2/3 VCC (tied to TRIG in astable mode).",
    ),
    7: PinDefinition(
        pin_number=7,
        name="DISCH",
        pin_type="Output",
        description="Open-collector discharge pin; discharges timing capacitor C through RB during t_L.",
    ),
    8: PinDefinition(
        pin_number=8,
        name="VCC",
        pin_type="Power",
        description="Positive supply voltage (NE555 recommended operating range: 4.5 V to 16 V).",
    ),
}


class NE555ElectricalLimits(BaseModel):
    """Recommended operating limits for NE555 (not universal across all 555 variants)."""

    variant: str = "NE555"
    vcc_min_v: float = 4.5
    vcc_max_v: float = 16.0
    figure_6_5_example_vcc_min_v: float = 5.0
    figure_6_5_example_vcc_max_v: float = 15.0
    output_max_current_ma: float = 200.0
    threshold_ratio: float = 2.0 / 3.0
    trigger_ratio: float = 1.0 / 3.0
    vcc_range_note: str = (
        "NE555 recommended operating VCC is 4.5 V to 16 V; Figure 6-5 shows a "
        "5 V to 15 V example supply label for the astable test circuit."
    )
    variant_warning: str = (
        "Limits apply to NE555 only; SE555 (up to 18 V) and CMOS 555 variants differ."
    )


NE555_LIMITS = NE555ElectricalLimits()


def _validate_positive_finite(value: Optional[float], name: str) -> float:
    """Validate that a required physical parameter is present, finite, and > 0."""
    if value is None:
        raise ValueError(f"{name} is required and cannot be None.")
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        raise ValueError(f"{name} must be a numeric value.")
    if not math.isfinite(value) or value <= 0.0:
        raise ValueError(f"{name} must be a finite positive number (got {value}).")
    return float(value)


def _validate_tolerance_pct(tol: Optional[float], name: str) -> Optional[float]:
    """Validate optional component tolerance percentage in [0, 100)."""
    if tol is None:
        return None
    if not isinstance(tol, (int, float)) or isinstance(tol, bool):
        raise ValueError(f"{name} must be numeric.")
    if not math.isfinite(tol) or tol < 0.0 or tol >= 100.0:
        raise ValueError(f"{name} must be in [0, 100) percent (got {tol}).")
    return float(tol)


def calculate_ne555_astable(
    ra_ohm: Optional[float],
    rb_ohm: Optional[float],
    c_farad: Optional[float],
    ra_tol_pct: Optional[float] = None,
    rb_tol_pct: Optional[float] = None,
    c_tol_pct: Optional[float] = None,
) -> AstableTimingResult:
    """Compute NE555 astable timing per TI xx555 datasheet (SLFS022K, Section 6.3.2).

    Formulas:
        t_H = ln(2) * (R_A + R_B) * C
        t_L = ln(2) * R_B * C
        T   = t_H + t_L = ln(2) * (R_A + 2 * R_B) * C
        f   = 1 / T
        output_waveform_duty_cycle = t_H / T = (R_A + R_B) / (R_A + 2 * R_B)
        output_driver_duty_cycle   = t_L / T = R_B / (R_A + 2 * R_B)
    """
    ra = _validate_positive_finite(ra_ohm, "ra_ohm")
    rb = _validate_positive_finite(rb_ohm, "rb_ohm")
    c = _validate_positive_finite(c_farad, "c_farad")

    ra_t = _validate_tolerance_pct(ra_tol_pct, "ra_tol_pct")
    rb_t = _validate_tolerance_pct(rb_tol_pct, "rb_tol_pct")
    c_t = _validate_tolerance_pct(c_tol_pct, "c_tol_pct")

    ln2 = math.log(2.0)
    t_high = ln2 * (ra + rb) * c
    t_low = ln2 * rb * c
    period = t_high + t_low
    frequency = 1.0 / period

    waveform_duty = t_high / period
    driver_duty = t_low / period

    freq_min: Optional[float] = None
    freq_max: Optional[float] = None
    tol_justification: Optional[str] = None

    if ra_t is not None and rb_t is not None and c_t is not None:
        ra_min = ra * (1.0 - ra_t / 100.0)
        ra_max = ra * (1.0 + ra_t / 100.0)
        rb_min = rb * (1.0 - rb_t / 100.0)
        rb_max = rb * (1.0 + rb_t / 100.0)
        c_min = c * (1.0 - c_t / 100.0)
        c_max = c * (1.0 + c_t / 100.0)

        t_max = ln2 * (ra_max + 2.0 * rb_max) * c_max
        t_min = ln2 * (ra_min + 2.0 * rb_min) * c_min
        freq_min = 1.0 / t_max
        freq_max = 1.0 / t_min
        tol_justification = (
            f"Worst-case component tolerances: RA ±{ra_t}%, RB ±{rb_t}%, C ±{c_t}%."
        )

    return AstableTimingResult(
        ra_ohm=ra,
        rb_ohm=rb,
        c_farad=c,
        t_high_s=t_high,
        t_low_s=t_low,
        period_s=period,
        frequency_hz=frequency,
        output_waveform_duty_cycle=waveform_duty,
        output_driver_duty_cycle=driver_duty,
        frequency_min_hz=freq_min,
        frequency_max_hz=freq_max,
        tolerance_justification=tol_justification,
        reference=NE555_DATASHEET_REF,
    )


def expected_pin_voltage_astable(
    pin_number: int,
    vcc_volts: Optional[float],
    *,
    topology: str = "NE555 astable",
    confirmed_by_student: bool = True,
) -> tuple[Optional[float], str]:
    """Return deterministic expected DC voltage (if well-defined) for a confirmed NE555 astable pin."""
    if pin_number not in NE555_PINS:
        raise ValueError(f"Invalid NE555 pin number: {pin_number}. Must be 1..8.")
    if not confirmed_by_student:
        return None, "Circuit model is not confirmed by the student; refusing to predict pin voltage."

    norm_topo = topology.strip().lower()
    if "ne555" not in norm_topo or "astable" not in norm_topo:
        return None, (
            f"Topology '{topology}' is not a confirmed NE555 astable circuit; "
            "cannot apply NE555 astable pin expectations."
        )

    if vcc_volts is None or not math.isfinite(vcc_volts) or vcc_volts <= 0.0:
        return None, "Supply voltage VCC is unknown or invalid; cannot compute expected pin voltage."

    if vcc_volts < NE555_LIMITS.vcc_min_v or vcc_volts > NE555_LIMITS.vcc_max_v:
        return None, (
            f"Supply voltage {vcc_volts:.3g} V is outside NE555 recommended operating "
            f"conditions ({NE555_LIMITS.vcc_min_v} V to {NE555_LIMITS.vcc_max_v} V)."
        )

    if pin_number == 1:
        return 0.0, "Pin 1 (GND) must be 0.0 V relative to circuit ground."
    if pin_number == 8:
        return float(vcc_volts), f"Pin 8 (VCC) must equal supply voltage {vcc_volts:.3g} V."
    if pin_number == 4:
        return float(vcc_volts), f"Pin 4 (RESET) is tied to VCC in standard astable mode ({vcc_volts:.3g} V)."
    if pin_number == 5:
        expected_cont = float(vcc_volts) * NE555_LIMITS.threshold_ratio
        return expected_cont, f"Pin 5 (CONT) internal divider reference is ~2/3 VCC ({expected_cont:.3g} V)."
    return None, (
        f"Pin {pin_number} ({NE555_PINS[pin_number].name}) depends on timing or circuit conditions in astable mode; "
        "do not use a single DC voltage expectation."
    )
