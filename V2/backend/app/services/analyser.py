import math
import uuid
from typing import Optional, Union

from app.models.observation import ComparisonVerdict, MeasurementUnit, VerdictType

_RESISTANCE_FACTORS: dict[str, float] = {
    "ohm": 1.0,
    "ohms": 1.0,
    "ω": 1.0,
    "Ω": 1.0,
    "kohm": 1e3,
    "kω": 1e3,
    "kΩ": 1e3,
    "k": 1e3,
    "mohm": 1e6,
    "mω": 1e6,
    "mΩ": 1e6,
}

_CAPACITANCE_FACTORS: dict[str, float] = {
    "f": 1.0,
    "mf": 1e-3,
    "uf": 1e-6,
    "µf": 1e-6,
    "μf": 1e-6,
    "nf": 1e-9,
    "pf": 1e-12,
}

_FREQUENCY_FACTORS: dict[str, float] = {
    "hz": 1.0,
    "khz": 1e3,
    "mhz": 1e6,
}

_VOLTAGE_FACTORS: dict[str, float] = {
    "v": 1.0,
    "mv": 1e-3,
}

_CURRENT_FACTORS: dict[str, float] = {
    "ma": 1.0,
    "a": 1e3,
    "ua": 1e-3,
    "µa": 1e-3,
}


def _convert_with_table(
    value: Optional[float],
    unit: Optional[str],
    table: dict[str, float],
    quantity_name: str,
    allow_zero: bool = False,
    allow_negative: bool = False,
) -> float:
    """Validate numeric value and convert to canonical unit using lookup table."""
    if value is None or isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{quantity_name} value must be numeric.")
    if not math.isfinite(value):
        raise ValueError(f"{quantity_name} value must be finite (got {value}).")
    if not allow_negative and value < 0.0:
        raise ValueError(f"{quantity_name} cannot be negative (got {value}).")
    if not allow_zero and value == 0.0:
        raise ValueError(f"{quantity_name} cannot be zero (got {value}).")
    if not unit or not isinstance(unit, str):
        raise ValueError(f"{quantity_name} unit is required.")

    key = unit.strip().lower()
    if key not in table:
        raise ValueError(f"Unsupported {quantity_name} unit: '{unit}'.")
    return float(value) * table[key]


def normalize_resistance_ohm(value: Optional[float], unit: Optional[str]) -> float:
    """Convert resistance to canonical Ohms (> 0)."""
    return _convert_with_table(value, unit, _RESISTANCE_FACTORS, "resistance")


def normalize_capacitance_f(value: Optional[float], unit: Optional[str]) -> float:
    """Convert capacitance to canonical Farads (> 0)."""
    return _convert_with_table(value, unit, _CAPACITANCE_FACTORS, "capacitance")


def normalize_frequency_hz(value: Optional[float], unit: Optional[str]) -> float:
    """Convert frequency to canonical Hz (>= 0)."""
    return _convert_with_table(
        value, unit, _FREQUENCY_FACTORS, "frequency", allow_zero=True
    )


def normalize_voltage_v(value: Optional[float], unit: Optional[str]) -> float:
    """Convert voltage to canonical Volts (signed)."""
    return _convert_with_table(
        value, unit, _VOLTAGE_FACTORS, "voltage", allow_zero=True, allow_negative=True
    )


def normalize_current_ma(value: Optional[float], unit: Optional[str]) -> float:
    """Convert current to canonical milliamps (signed)."""
    return _convert_with_table(
        value, unit, _CURRENT_FACTORS, "current", allow_zero=True, allow_negative=True
    )


_CONTINUITY_CONNECTED_VALUES: frozenset[str] = frozenset(
    {"CONTINUITY", "CONNECTED", "BEEP", "SHORT", "PASS"}
)
_CONTINUITY_OPEN_VALUES: frozenset[str] = frozenset(
    {"OPEN", "OL", "NO_CONTINUITY", "DISCONNECTED", "FAIL"}
)


def canonical_unit_group(unit: str) -> str:
    """Return canonical unit family for compatibility checking."""
    u = unit.strip()
    u_lower = u.lower()
    if u in (MeasurementUnit.HIGH.value, MeasurementUnit.LOW.value) or u_lower in (
        "high",
        "low",
    ):
        return "LOGIC"
    if u_lower == "continuity":
        return MeasurementUnit.CONTINUITY.value
    if u_lower in _FREQUENCY_FACTORS:
        return MeasurementUnit.HZ.value
    if u_lower in _VOLTAGE_FACTORS:
        return MeasurementUnit.V.value
    if u_lower in _CURRENT_FACTORS:
        return MeasurementUnit.MA.value
    if u_lower in _RESISTANCE_FACTORS:
        return MeasurementUnit.OHM.value
    raise ValueError(f"Unsupported measurement unit: '{unit}'.")


def are_measurement_units_compatible(
    expected_unit: Optional[str], measured_unit: Optional[str]
) -> bool:
    """Return True if measured_unit belongs to the same physical unit family as expected_unit."""
    if expected_unit is None or measured_unit is None:
        return False
    try:
        return canonical_unit_group(expected_unit) == canonical_unit_group(measured_unit)
    except ValueError:
        return False


def _canonicalize_pair(
    value: Optional[Union[float, str]],
    unit: str,
) -> tuple[Union[float, str], str]:
    """Convert a measured or expected quantity into canonical backend units."""
    u = unit.strip()
    u_lower = u.lower()

    if u in (MeasurementUnit.HIGH.value, MeasurementUnit.LOW.value) or u_lower in (
        "high",
        "low",
    ):
        canon_logic = u.upper()
        if value is not None:
            if isinstance(value, bool) or not isinstance(value, str):
                raise ValueError(
                    f"Logic unit '{unit}' requires string value 'HIGH'/'LOW' or None, got {value!r}."
                )
            val_upper = value.strip().upper()
            if val_upper not in ("HIGH", "LOW") or val_upper != canon_logic:
                raise ValueError(
                    f"Conflicting logic value {value!r} and unit {unit!r}."
                )
        return canon_logic, "LOGIC"

    if u_lower == "continuity":
        if value is None:
            return "CONTINUITY", MeasurementUnit.CONTINUITY.value
        if isinstance(value, bool) or not isinstance(value, str):
            raise ValueError(
                f"Continuity unit '{unit}' requires 'CONTINUITY'/'CONNECTED' or 'OPEN', got {value!r}."
            )
        val_upper = value.strip().upper().replace(" ", "_")
        if val_upper in _CONTINUITY_CONNECTED_VALUES:
            return "CONTINUITY", MeasurementUnit.CONTINUITY.value
        if val_upper in _CONTINUITY_OPEN_VALUES:
            return "OPEN", MeasurementUnit.CONTINUITY.value
        raise ValueError(f"Unsupported continuity value: {value!r}.")

    if not isinstance(value, (int, float)) or isinstance(value, bool):
        raise ValueError(f"Numeric value required for unit '{unit}', got {value!r}.")
    if not math.isfinite(value):
        raise ValueError(f"Measurement value must be finite (got {value}).")

    if u_lower in _FREQUENCY_FACTORS:
        return normalize_frequency_hz(float(value), u), MeasurementUnit.HZ.value
    if u_lower in _VOLTAGE_FACTORS:
        return normalize_voltage_v(float(value), u), MeasurementUnit.V.value
    if u_lower in _CURRENT_FACTORS:
        return normalize_current_ma(float(value), u), MeasurementUnit.MA.value
    if u_lower in _RESISTANCE_FACTORS:
        return normalize_resistance_ohm(float(value), u), MeasurementUnit.OHM.value

    raise ValueError(f"Unsupported measurement unit: '{unit}'.")


def _validate_optional_non_negative_finite(
    value: Optional[float], name: str
) -> Optional[float]:
    """Validate optional numeric parameter is finite and >= 0."""
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be numeric.")
    if not math.isfinite(value) or value < 0.0:
        raise ValueError(f"{name} must be finite and >= 0 (got {value}).")
    return float(value)


def compare_measurement(
    *,
    expected_value: Optional[Union[float, str]],
    expected_unit: Optional[str],
    measured_value: Optional[Union[float, str]],
    measured_unit: Optional[str],
    expected_min: Optional[float] = None,
    expected_max: Optional[float] = None,
    tolerance_pct: Optional[float] = None,
    tolerance_abs: Optional[float] = None,
    instrument_accuracy_pct: Optional[float] = None,
    instrument_full_scale: Optional[float] = None,
    instrument_resolution: Optional[float] = None,
    tolerance_justification: Optional[str] = None,
) -> ComparisonVerdict:
    """Deterministically compare a student measurement against an expected value.

    Never silently applies an arbitrary global tolerance. Returns INCONCLUSIVE
    whenever expected value, measured value, unit compatibility, or a justified
    tolerance is missing.
    """
    verdict_id = f"vrd_{uuid.uuid4().hex[:12]}"

    if expected_value is None or expected_unit is None:
        return ComparisonVerdict(
            verdict_id=verdict_id,
            verdict=VerdictType.INCONCLUSIVE,
            expected_value=expected_value,
            expected_unit=expected_unit,
            measured_value=measured_value,
            measured_unit=measured_unit,
            within_tolerance=False,
            reasoning="Expected reference value is unknown; cannot deterministically verify measurement.",
        )

    if measured_value is None or measured_unit is None:
        return ComparisonVerdict(
            verdict_id=verdict_id,
            verdict=VerdictType.INCONCLUSIVE,
            expected_value=expected_value,
            expected_unit=expected_unit,
            measured_value=measured_value,
            measured_unit=measured_unit,
            within_tolerance=False,
            reasoning="Measured value or unit is missing.",
        )

    try:
        exp_canon, exp_canon_unit = _canonicalize_pair(expected_value, expected_unit)
        meas_canon, meas_canon_unit = _canonicalize_pair(measured_value, measured_unit)
    except ValueError as exc:
        return ComparisonVerdict(
            verdict_id=verdict_id,
            verdict=VerdictType.INCONCLUSIVE,
            expected_value=expected_value,
            expected_unit=expected_unit,
            measured_value=measured_value,
            measured_unit=measured_unit,
            within_tolerance=False,
            reasoning=f"Invalid measurement or unit: {exc}",
        )

    if exp_canon_unit != meas_canon_unit:
        return ComparisonVerdict(
            verdict_id=verdict_id,
            verdict=VerdictType.INCONCLUSIVE,
            expected_value=exp_canon,
            expected_unit=exp_canon_unit,
            measured_value=meas_canon,
            measured_unit=meas_canon_unit,
            within_tolerance=False,
            reasoning=(
                f"Unit mismatch: expected canonical unit '{exp_canon_unit}', "
                f"but measured '{meas_canon_unit}'."
            ),
        )

    # Logic-level comparison (HIGH / LOW) or Continuity comparison (CONTINUITY / OPEN)
    if exp_canon_unit in ("LOGIC", MeasurementUnit.CONTINUITY.value):
        matched = exp_canon == meas_canon
        label = "Logic state" if exp_canon_unit == "LOGIC" else "Continuity state"
        just = (
            "Exact discrete logic state comparison."
            if exp_canon_unit == "LOGIC"
            else "Exact discrete continuity state comparison."
        )
        return ComparisonVerdict(
            verdict_id=verdict_id,
            verdict=VerdictType.MATCH if matched else VerdictType.MISMATCH,
            expected_value=exp_canon,
            expected_unit=exp_canon_unit,
            measured_value=meas_canon,
            measured_unit=meas_canon_unit,
            tolerance_abs=0.0,
            tolerance_pct=0.0,
            tolerance_justification=just,
            within_tolerance=matched,
            reasoning=(
                f"{label} {meas_canon} matches expected {exp_canon}."
                if matched
                else f"{label} {meas_canon} does not match expected {exp_canon}."
            ),
        )

    assert isinstance(exp_canon, float) and isinstance(meas_canon, float)

    # Validate min/max bounds strictly (reject incomplete, non-finite, or reversed pairs)
    if (expected_min is None) != (expected_max is None):
        raise ValueError(
            "Incomplete min/max bounds: both expected_min and expected_max must be provided together."
        )

    has_min_max = expected_min is not None and expected_max is not None
    if has_min_max:
        assert expected_min is not None and expected_max is not None
        if (
            isinstance(expected_min, bool)
            or isinstance(expected_max, bool)
            or not isinstance(expected_min, (int, float))
            or not isinstance(expected_max, (int, float))
            or not math.isfinite(expected_min)
            or not math.isfinite(expected_max)
        ):
            raise ValueError("expected_min and expected_max must be finite numeric values.")
        if expected_min > expected_max:
            raise ValueError("expected_min cannot exceed expected_max.")

    tol_pct_val = _validate_optional_non_negative_finite(tolerance_pct, "tolerance_pct")
    tol_abs_val = _validate_optional_non_negative_finite(tolerance_abs, "tolerance_abs")
    inst_acc_val = _validate_optional_non_negative_finite(
        instrument_accuracy_pct, "instrument_accuracy_pct"
    )
    inst_res_val = _validate_optional_non_negative_finite(
        instrument_resolution, "instrument_resolution"
    )
    inst_fs_val: Optional[float] = None
    if instrument_full_scale is not None:
        if (
            isinstance(instrument_full_scale, bool)
            or not isinstance(instrument_full_scale, (int, float))
            or not math.isfinite(instrument_full_scale)
            or instrument_full_scale <= 0.0
        ):
            raise ValueError("instrument_full_scale must be finite and > 0.")
        inst_fs_val = float(instrument_full_scale)

    has_tol_pct = tol_pct_val is not None
    has_tol_abs = tol_abs_val is not None

    if has_min_max and (has_tol_pct or has_tol_abs):
        raise ValueError(
            "Conflicting tolerance specifications: provide either expected_min/expected_max "
            "or tolerance_pct/tolerance_abs, not both."
        )

    if not (has_min_max or has_tol_pct or has_tol_abs):
        return ComparisonVerdict(
            verdict_id=verdict_id,
            verdict=VerdictType.INCONCLUSIVE,
            expected_value=exp_canon,
            expected_unit=exp_canon_unit,
            measured_value=meas_canon,
            measured_unit=meas_canon_unit,
            within_tolerance=False,
            reasoning=(
                "No component tolerance or justified measurement tolerance was supplied; "
                "refusing to apply an arbitrary global tolerance."
            ),
        )

    if not tolerance_justification or not tolerance_justification.strip():
        return ComparisonVerdict(
            verdict_id=verdict_id,
            verdict=VerdictType.INCONCLUSIVE,
            expected_value=exp_canon,
            expected_unit=exp_canon_unit,
            measured_value=meas_canon,
            measured_unit=meas_canon_unit,
            within_tolerance=False,
            reasoning="Tolerance justification is missing; cannot validate acceptance bounds.",
        )

    if has_min_max:
        assert expected_min is not None and expected_max is not None
        lower = float(expected_min)
        upper = float(expected_max)
    else:
        base_half_band = 0.0
        if tol_pct_val is not None:
            base_half_band += abs(exp_canon) * (tol_pct_val / 100.0)
        if tol_abs_val is not None:
            base_half_band += tol_abs_val
        lower = exp_canon - base_half_band
        upper = exp_canon + base_half_band

    justification_parts = [tolerance_justification.strip()]

    # Account for instrument uncertainty using reference quantity or full-scale range (never measured value)
    if inst_acc_val is not None:
        if inst_fs_val is not None:
            inst_margin = inst_fs_val * (inst_acc_val / 100.0)
            justification_parts.append(
                f"Instrument accuracy ±{inst_acc_val}% of {inst_fs_val} {exp_canon_unit} full scale"
            )
        elif exp_canon != 0.0:
            inst_margin = abs(exp_canon) * (inst_acc_val / 100.0)
            justification_parts.append(
                f"Instrument accuracy ±{inst_acc_val}% of expected {exp_canon} {exp_canon_unit}"
            )
        else:
            return ComparisonVerdict(
                verdict_id=verdict_id,
                verdict=VerdictType.INCONCLUSIVE,
                expected_value=exp_canon,
                expected_unit=exp_canon_unit,
                measured_value=meas_canon,
                measured_unit=meas_canon_unit,
                within_tolerance=False,
                reasoning=(
                    "Instrument accuracy % is ambiguous when expected_value is 0 without "
                    "instrument_full_scale."
                ),
            )
        lower -= inst_margin
        upper += inst_margin

    if inst_res_val is not None:
        lower -= inst_res_val
        upper += inst_res_val
        justification_parts.append(
            f"Instrument resolution ±{inst_res_val} {exp_canon_unit}"
        )

    effective_half_band = max(upper - exp_canon, exp_canon - lower)
    effective_pct = (
        (effective_half_band / abs(exp_canon)) * 100.0 if exp_canon != 0.0 else None
    )
    within = lower <= meas_canon <= upper
    full_justification = "; ".join(justification_parts)

    reasoning = (
        f"Measured {meas_canon:.6g} {meas_canon_unit} is within [{lower:.6g}, {upper:.6g}] {exp_canon_unit} "
        f"(expected {exp_canon:.6g} {exp_canon_unit}; {full_justification})."
        if within
        else f"Measured {meas_canon:.6g} {meas_canon_unit} is outside [{lower:.6g}, {upper:.6g}] {exp_canon_unit} "
        f"(expected {exp_canon:.6g} {exp_canon_unit}; {full_justification})."
    )

    return ComparisonVerdict(
        verdict_id=verdict_id,
        verdict=VerdictType.MATCH if within else VerdictType.MISMATCH,
        expected_value=exp_canon,
        expected_unit=exp_canon_unit,
        measured_value=meas_canon,
        measured_unit=meas_canon_unit,
        tolerance_abs=effective_half_band,
        tolerance_pct=effective_pct,
        tolerance_justification=full_justification,
        within_tolerance=within,
        reasoning=reasoning,
    )
