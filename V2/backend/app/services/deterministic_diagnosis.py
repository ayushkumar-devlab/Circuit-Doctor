import math
from typing import Optional

from app.models.api import SoftwareAnalysisResult
from app.models.circuit import (
    CircuitConnection,
    CircuitModel,
    ClaimTag,
    ComponentSpec,
)
from app.models.hypothesis import Hypothesis, HypothesisStatus, HypothesisUpdateProposal
from app.models.observation import ComparisonVerdict, MeasurementInput, VerdictType
from app.models.session import TestStep
from app.reference_packs.ne555_astable import (
    NE555_DATASHEET_REF,
    NE555_LIMITS,
    calculate_ne555_astable,
    expected_pin_voltage_astable,
    validate_ne555_astable_connections,
)
from app.services.analyser import normalize_capacitance_f, normalize_resistance_ohm

SUPPLY_REFERENCE_NODES: frozenset[str] = frozenset(
    {"VCC", "GND", "VSS", "VDD", "SUPPLY", "0V", "PSU", "BATTERY"}
)


def _node_component_name(node: str) -> str:
    clean = node.strip()
    if "." in clean:
        return clean.split(".", 1)[0].strip()
    return clean


def validate_manual_circuit(circuit_model: CircuitModel) -> CircuitModel:
    """Validate student-entered circuit components and explicit pin connections.

    Never labels student-entered data as visually OBSERVED; uncertain entries stay ASSUMED,
    while explicitly entered entries are tagged STUDENT_ENTERED.
    """
    topology = (circuit_model.topology or "").strip()
    variant = (circuit_model.variant or "").strip()
    if not topology:
        raise ValueError("Circuit topology is required for manual entry.")
    if not variant:
        raise ValueError("IC variant or circuit family is required for manual entry.")

    if circuit_model.vcc_volts is not None:
        if not math.isfinite(circuit_model.vcc_volts) or circuit_model.vcc_volts <= 0.0:
            raise ValueError("Supply VCC must be a positive finite voltage.")
    if circuit_model.vcc_tolerance_pct is not None:
        if (
            not math.isfinite(circuit_model.vcc_tolerance_pct)
            or circuit_model.vcc_tolerance_pct < 0.0
            or circuit_model.vcc_tolerance_pct >= 100.0
        ):
            raise ValueError("Supply tolerance must be in [0, 100) percent.")

    if not circuit_model.components:
        raise ValueError("At least one component must be entered in manual mode.")

    seen_names: set[str] = set()
    validated_components: list[ComponentSpec] = []
    for comp in circuit_model.components:
        name = (comp.name or "").strip()
        kind = (comp.kind or "").strip()
        if not name or not kind:
            raise ValueError("Every component must have a non-empty name and kind.")
        key = name.upper()
        if key in seen_names:
            raise ValueError(f"Duplicate component identifier '{name}'.")
        seen_names.add(key)

        if comp.value is not None:
            if not math.isfinite(comp.value) or comp.value <= 0.0:
                raise ValueError(f"Component '{name}' value must be finite and positive.")
            if not (comp.unit and comp.unit.strip()):
                raise ValueError(f"Component '{name}' requires a unit when a value is specified.")
        if comp.tolerance_pct is not None:
            if (
                not math.isfinite(comp.tolerance_pct)
                or comp.tolerance_pct < 0.0
                or comp.tolerance_pct >= 100.0
            ):
                raise ValueError(f"Component '{name}' tolerance must be in [0, 100) percent.")

        normalized_tag = (
            ClaimTag.ASSUMED if comp.tag == ClaimTag.ASSUMED else ClaimTag.STUDENT_ENTERED
        )
        validated_components.append(
            ComponentSpec(
                name=name,
                kind=kind,
                value=comp.value,
                unit=comp.unit.strip() if comp.unit else None,
                tolerance_pct=comp.tolerance_pct,
                confidence=1.0 if normalized_tag == ClaimTag.STUDENT_ENTERED else 0.5,
                tag=normalized_tag,
            )
        )

    validated_connections: list[CircuitConnection] = []
    for conn in circuit_model.connections:
        from_node = (conn.from_node or "").strip()
        to_node = (conn.to_node or "").strip()
        if not from_node or not to_node:
            raise ValueError("Connections must specify both source and destination nodes.")
        if from_node.upper() == to_node.upper():
            raise ValueError(f"Self-connection '{from_node}' -> '{to_node}' is invalid.")

        for endpoint in (from_node, to_node):
            comp_ref = _node_component_name(endpoint).upper()
            if comp_ref not in seen_names and comp_ref not in SUPPLY_REFERENCE_NODES:
                raise ValueError(
                    f"Connection endpoint '{endpoint}' references unknown component '{_node_component_name(endpoint)}'."
                )

        conn_tag = (
            ClaimTag.ASSUMED if conn.tag == ClaimTag.ASSUMED else ClaimTag.STUDENT_ENTERED
        )
        validated_connections.append(
            CircuitConnection(
                from_node=from_node,
                to_node=to_node,
                tag=conn_tag,
                notes=conn.notes.strip() if conn.notes else None,
            )
        )

    return CircuitModel(
        topology=topology,
        variant=variant,
        vcc_volts=circuit_model.vcc_volts,
        vcc_tolerance_pct=circuit_model.vcc_tolerance_pct,
        components=validated_components,
        connections=validated_connections,
        missing_info=[m.strip() for m in circuit_model.missing_info if m and m.strip()],
        confirmed_by_student=False,
    )


def _is_supported_ne555_astable(circuit: CircuitModel) -> bool:
    return (
        circuit.variant.strip().upper() == "NE555"
        and "astable" in circuit.topology.strip().lower()
    )


def _ne555_vcc_in_range(vcc_volts: Optional[float]) -> bool:
    return (
        vcc_volts is not None
        and NE555_LIMITS.vcc_min_v <= vcc_volts <= NE555_LIMITS.vcc_max_v
    )


def _find_timing_components(
    circuit: CircuitModel,
) -> tuple[Optional[ComponentSpec], Optional[ComponentSpec], Optional[ComponentSpec]]:
    ra = next((c for c in circuit.components if c.name.strip().upper() == "RA"), None)
    rb = next((c for c in circuit.components if c.name.strip().upper() == "RB"), None)
    cap = next(
        (c for c in circuit.components if c.name.strip().upper() in ("C", "C1")), None
    )
    return ra, rb, cap


def _build_ne555_frequency_test(
    circuit: CircuitModel,
    *,
    test_id: str,
    investigates: list[str],
) -> TestStep:
    ra, rb, cap = _find_timing_components(circuit)
    exp_text = "Unknown"
    exp_num: Optional[float] = None
    exp_unit: Optional[str] = None
    tol_pct: Optional[float] = None
    tol_just: Optional[str] = None

    if (
        ra is not None
        and rb is not None
        and cap is not None
        and ra.value is not None
        and rb.value is not None
        and cap.value is not None
        and ra.unit
        and rb.unit
        and cap.unit
    ):
        try:
            ra_ohm = normalize_resistance_ohm(ra.value, ra.unit)
            rb_ohm = normalize_resistance_ohm(rb.value, rb.unit)
            c_f = normalize_capacitance_f(cap.value, cap.unit)
            timing = calculate_ne555_astable(
                ra_ohm,
                rb_ohm,
                c_f,
                ra_tol_pct=ra.tolerance_pct,
                rb_tol_pct=rb.tolerance_pct,
                c_tol_pct=cap.tolerance_pct,
            )
            exp_num = round(timing.frequency_hz, 4)
            exp_unit = "Hz"
            exp_text = f"{exp_num} Hz"
            if timing.frequency_min_hz is not None and timing.frequency_max_hz is not None and timing.frequency_hz > 0:
                half_span = max(
                    abs(timing.frequency_max_hz - timing.frequency_hz),
                    abs(timing.frequency_hz - timing.frequency_min_hz),
                )
                tol_pct = round((half_span / timing.frequency_hz) * 100.0, 2)
                tol_just = "Propagated from student-supplied RA, RB, and C tolerances."
        except ValueError:
            pass

    return TestStep(
        test_id=test_id,
        objective="Measure NE555 output oscillation frequency at Pin 3",
        instrument="Oscilloscope or Frequency Counter",
        test_point="Pin 3 (OUT) to Pin 1 (GND)",
        procedure=[
            "Verify power supply is within NE555 limits (4.5 V to 16 V).",
            "Connect probe to Pin 3 (OUT) and reference lead to Pin 1 (GND).",
            "Record the measured output frequency in Hz.",
        ],
        expected_result_text=exp_text,
        expected_numeric=exp_num,
        expected_unit=exp_unit,
        tolerance_pct=tol_pct,
        tolerance_justification=tol_just,
        safety="Verify probe ground clip is connected only to circuit GND.",
        investigates_hypothesis_ids=investigates,
        completed=False,
    )


def generate_deterministic_initial_diagnosis(
    *,
    problem_description: str,
    confirmed_circuit: CircuitModel,
) -> tuple[list[Hypothesis], TestStep, str]:
    """Generate deterministic hypotheses and first test without calling Gemini or Groq."""
    if _is_supported_ne555_astable(confirmed_circuit) and _ne555_vcc_in_range(
        confirmed_circuit.vcc_volts
    ):
        assert confirmed_circuit.vcc_volts is not None
        topo_val = validate_ne555_astable_connections(confirmed_circuit)
        hyps = [
            Hypothesis(
                id="H1",
                title="Pin 4 (RESET) or supply rail not holding operating voltage",
                evidence_summary=f"Manual diagnostic mode for NE555 astable ({problem_description[:80]})",
                tag=ClaimTag.ASSUMED,
                status=HypothesisStatus.OPEN,
                rationale="NE555 requires Pin 4 (RESET) tied high near VCC to oscillate.",
            ),
            Hypothesis(
                id="H2",
                title="Astable RC timing network (RA, RB, C) fault or wrong frequency",
                evidence_summary="Pending Pin 3 output frequency verification.",
                tag=ClaimTag.ASSUMED,
                status=HypothesisStatus.OPEN,
                rationale="Open, shorted, or incorrect RA/RB/C prevents expected astable timing.",
            ),
        ]
        if topo_val.missing_connections or topo_val.incorrect_connections or topo_val.ambiguous_connections:
            issues = (
                topo_val.incorrect_connections
                + topo_val.missing_connections
                + topo_val.ambiguous_connections
            )
            hyps.append(
                Hypothesis(
                    id="H3",
                    title="Incomplete or incorrect NE555 astable wiring connections",
                    evidence_summary="; ".join(issues)[:300],
                    tag=ClaimTag.ASSUMED,
                    status=HypothesisStatus.SUPPORTED if topo_val.incorrect_connections else HypothesisStatus.OPEN,
                    rationale="Standard NE555 astable operation requires all 8 power, reset, timing, and bypass connections.",
                )
            )

        exp_v, _ = expected_pin_voltage_astable(
            4,
            confirmed_circuit.vcc_volts,
            topology=confirmed_circuit.topology,
            confirmed_by_student=True,
        )
        has_tol = confirmed_circuit.vcc_tolerance_pct is not None
        t1 = TestStep(
            test_id="T1",
            objective="Measure Pin 4 (RESET) DC voltage relative to Pin 1 (GND)",
            instrument="Multimeter (DC Volts)",
            test_point="Pin 4 (RESET) to Pin 1 (GND)",
            procedure=[
                "Set multimeter to DC Volts.",
                "Place black probe on Pin 1 (GND) and red probe on Pin 4 (RESET).",
                "Record the measured DC voltage.",
            ],
            expected_result_text=f"{exp_v:.3g} V" if exp_v is not None else "Unknown",
            expected_numeric=exp_v,
            expected_unit="V" if exp_v is not None else None,
            tolerance_pct=confirmed_circuit.vcc_tolerance_pct if has_tol else None,
            tolerance_justification=(
                "Student-supplied VCC tolerance" if has_tol else None
            ),
            safety="Verify multimeter is in DC Volts mode before probing.",
            investigates_hypothesis_ids=["H1"],
            completed=False,
        )
        return (
            hyps,
            t1,
            "Manual deterministic mode (NE555 reference pack): start by verifying Pin 4 (RESET) voltage.",
        )

    # Unsupported IC, non-NE555 variant, or out-of-range/missing VCC -> never fabricate specs
    hyps = [
        Hypothesis(
            id="H1",
            title=f"Manual bench investigation ({confirmed_circuit.topology}, {confirmed_circuit.variant})",
            evidence_summary="No automated reference pack applies; expected values marked Unknown.",
            tag=ClaimTag.ASSUMED,
            status=HypothesisStatus.OPEN,
            rationale=(
                "Circuit variant or operating conditions fall outside the NE555 astable "
                "reference pack; measurements are recorded without fabricated expectations."
            ),
        )
    ]
    t1 = TestStep(
        test_id="T1",
        objective="Record primary bench measurement for manual inspection",
        instrument="Multimeter or Oscilloscope",
        test_point="Primary test node to GND",
        procedure=[
            "Verify supply polarity and safe current limit.",
            "Measure the target node voltage, current, or frequency.",
            "Record the observed measurement and notes.",
        ],
        expected_result_text="Unknown",
        expected_numeric=None,
        expected_unit=None,
        tolerance_pct=None,
        tolerance_justification=None,
        safety="Confirm probe settings and supply limits before energizing circuit.",
        investigates_hypothesis_ids=["H1"],
        completed=False,
    )
    return (
        hyps,
        t1,
        "Manual deterministic mode (unsupported topology/variant): expected values set to Unknown.",
    )


def generate_deterministic_followup_diagnosis(
    *,
    confirmed_circuit: CircuitModel,
    hypotheses: list[Hypothesis],
    existing_tests: list[TestStep],
    latest_measurement: MeasurementInput,
    latest_verdict: ComparisonVerdict,
) -> tuple[list[HypothesisUpdateProposal], Optional[TestStep], str]:
    """Update hypotheses deterministically and issue next reference-pack test if applicable."""
    current_test = next(
        (t for t in existing_tests if t.test_id == latest_measurement.test_id), None
    )
    target_hyp_ids = current_test.investigates_hypothesis_ids if current_test else []
    proposals: list[HypothesisUpdateProposal] = []

    for hid in target_hyp_ids:
        hyp = next((h for h in hypotheses if h.id == hid), None)
        if hyp is None or hyp.status == HypothesisStatus.ELIMINATED:
            continue
        if latest_verdict.verdict == VerdictType.MATCH:
            proposals.append(
                HypothesisUpdateProposal(
                    hypothesis_id=hid,
                    proposed_status=HypothesisStatus.ELIMINATED,
                    reason=f"{latest_measurement.test_id} matched deterministic expectation.",
                )
            )
        elif latest_verdict.verdict == VerdictType.MISMATCH:
            proposals.append(
                HypothesisUpdateProposal(
                    hypothesis_id=hid,
                    proposed_status=HypothesisStatus.SUPPORTED,
                    reason=f"{latest_measurement.test_id} did not match deterministic expectation.",
                )
            )

    next_test: Optional[TestStep] = None
    existing_ids = {t.test_id for t in existing_tests}
    if (
        _is_supported_ne555_astable(confirmed_circuit)
        and _ne555_vcc_in_range(confirmed_circuit.vcc_volts)
        and "T2" not in existing_ids
        and any(h.id == "H2" and h.status != HypothesisStatus.ELIMINATED for h in hypotheses)
        and latest_verdict.verdict != VerdictType.MISMATCH
    ):
        next_test = _build_ne555_frequency_test(
            confirmed_circuit, test_id="T2", investigates=["H2"]
        )

    note = (
        f"Manual deterministic evaluation recorded {latest_verdict.verdict.value} "
        f"for {latest_measurement.test_id}."
    )
    return proposals, next_test, note


def compute_software_analysis(
    confirmed_circuit: Optional[CircuitModel],
    *,
    allow_unconfirmed: bool = False,
) -> Optional[SoftwareAnalysisResult]:
    """Compute theoretical NE555 astable timing from confirmed component values without physical measurements."""
    if confirmed_circuit is None or (
        not allow_unconfirmed and not confirmed_circuit.confirmed_by_student
    ):
        return None

    if not _is_supported_ne555_astable(confirmed_circuit):
        return SoftwareAnalysisResult(
            supported=False,
            circuit_family=f"{confirmed_circuit.topology} ({confirmed_circuit.variant})",
            source_label="CALCULATED",
            notes=(
                "Software-only theoretical calculation is currently supported only for "
                "confirmed NE555 astable circuits."
            ),
        )

    ra, rb, cap = _find_timing_components(confirmed_circuit)
    if (
        ra is None
        or rb is None
        or cap is None
        or ra.value is None
        or rb.value is None
        or cap.value is None
        or not ra.unit
        or not rb.unit
        or not cap.unit
    ):
        return SoftwareAnalysisResult(
            supported=False,
            circuit_family="NE555 astable",
            source_label="CALCULATED",
            datasheet_reference=NE555_DATASHEET_REF.page_note,
            notes=(
                "Cannot compute theoretical NE555 timing: RA, RB, and C1/C values with units "
                "are required in the confirmed circuit."
            ),
        )

    try:
        ra_ohm = normalize_resistance_ohm(ra.value, ra.unit)
        rb_ohm = normalize_resistance_ohm(rb.value, rb.unit)
        c_f = normalize_capacitance_f(cap.value, cap.unit)
        timing = calculate_ne555_astable(
            ra_ohm,
            rb_ohm,
            c_f,
            ra_tol_pct=ra.tolerance_pct,
            rb_tol_pct=rb.tolerance_pct,
            c_tol_pct=cap.tolerance_pct,
        )
    except ValueError as exc:
        return SoftwareAnalysisResult(
            supported=False,
            circuit_family="NE555 astable",
            source_label="CALCULATED",
            datasheet_reference=NE555_DATASHEET_REF.page_note,
            notes=f"Cannot compute theoretical NE555 timing: {exc}",
        )

    return SoftwareAnalysisResult(
        supported=True,
        circuit_family="NE555 astable",
        source_label="CALCULATED",
        frequency_hz=round(timing.frequency_hz, 4),
        period_s=round(timing.period_s, 6),
        t_high_s=round(timing.t_high_s, 6),
        t_low_s=round(timing.t_low_s, 6),
        output_waveform_duty_cycle=round(timing.output_waveform_duty_cycle * 100.0, 2),
        output_driver_duty_cycle=round(timing.output_driver_duty_cycle * 100.0, 2),
        frequency_min_hz=round(timing.frequency_min_hz, 4) if timing.frequency_min_hz is not None else None,
        frequency_max_hz=round(timing.frequency_max_hz, 4) if timing.frequency_max_hz is not None else None,
        tolerance_justification=timing.tolerance_justification,
        datasheet_reference=NE555_DATASHEET_REF.page_note,
        notes=(
            "Theoretical values calculated deterministically from confirmed component values "
            "(not simulated and not physically measured on a bench)."
        ),
    )
