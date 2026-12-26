import math
import re
from typing import Optional
from pydantic import BaseModel, Field

from app.models.circuit import CircuitModel, ClaimTag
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
        description="Control voltage (~2/3 VCC internal divider). Typically bypassed to GND with C2, a 10 nF capacitor.",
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
        description="Open-collector discharge pin; discharges timing capacitor C1 through R2 during the low interval.",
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
            f"Worst-case component tolerances: R1 ±{ra_t}%, R2 ±{rb_t}%, C1 ±{c_t}%."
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


class NE555TopologyValidationResult(BaseModel):
    """Deterministic validation result for standard NE555 astable connections."""

    topology_verified: bool
    missing_connections: list[str] = Field(default_factory=list)
    incorrect_connections: list[str] = Field(default_factory=list)
    ambiguous_connections: list[str] = Field(default_factory=list)
    observed_connections: list[str] = Field(default_factory=list)
    assumed_connections: list[str] = Field(default_factory=list)
    confirmed_connections: list[str] = Field(default_factory=list)


_VCC_NAMES: frozenset[str] = frozenset({"VCC", "VDD", "SUPPLY", "PSU", "BATTERY"})
_GND_NAMES: frozenset[str] = frozenset({"GND", "VSS", "0V", "GROUND"})
_PASSIVE_TERMINAL_1: frozenset[str] = frozenset(
    {"1", "T1", "P1", "TERMINAL_1", "TERMINAL1", "A", "LEFT", "LEAD_1", "LEAD1", "POS", "PLUS", "+", "ANODE"}
)
_PASSIVE_TERMINAL_2: frozenset[str] = frozenset(
    {"2", "T2", "P2", "TERMINAL_2", "TERMINAL2", "B", "RIGHT", "LEAD_2", "LEAD2", "NEG", "MINUS", "-", "CATHODE"}
)
_POLARIZED_POS: frozenset[str] = frozenset({"POS", "PLUS", "+", "ANODE"})
_POLARIZED_NEG: frozenset[str] = frozenset({"NEG", "MINUS", "-", "CATHODE"})


def _identify_ne555_components(
    circuit: CircuitModel,
) -> tuple[str, Optional[str], Optional[str], Optional[str], Optional[str]]:
    """Return canonical component IDs (ic_id, ra_id, rb_id, c1_id, c2_id)."""
    ic_id = "NE555"
    for comp in circuit.components:
        kind_l = comp.kind.strip().lower()
        name_u = comp.name.strip().upper()
        if "555" in kind_l or "555" in name_u or kind_l in ("ic", "timer"):
            ic_id = comp.name.strip()
            break

    by_upper = {c.name.strip().upper(): c.name.strip() for c in circuit.components}
    ra_id = by_upper.get("R1") or by_upper.get("RA")
    rb_id = by_upper.get("R2") or by_upper.get("RB")
    c1_id = by_upper.get("C1") or by_upper.get("C")
    c2_id = by_upper.get("C2")
    return ic_id, ra_id, rb_id, c1_id, c2_id


def _canonicalize_terminal(
    raw_node: str,
    *,
    ic_id: str,
    passive_ids: set[str],
) -> tuple[Optional[str], Optional[str], Optional[str]]:
    """Parse an endpoint into (canonical_node, component_role, polarity_tag).

    Returns (None, None, reason) if the endpoint lacks an unambiguous terminal.
    """
    node = raw_node.strip()
    if not node:
        return None, None, "Empty connection endpoint."

    if "." not in node:
        up = node.upper()
        if up in _VCC_NAMES:
            return "VCC", "SUPPLY", None
        if up in _GND_NAMES:
            return "GND", "GND", None
        return None, None, f"Ambiguous endpoint '{node}' must specify an explicit terminal (e.g., '{node}.terminal_1')."

    comp_part, term_part = (p.strip() for p in node.split(".", 1))
    comp_up = comp_part.upper()
    term_up = term_part.upper()

    if not term_part:
        return None, None, f"Ambiguous endpoint '{node}' has an empty terminal."

    if comp_up in _VCC_NAMES:
        if term_up in ("POS", "PLUS", "+", "OUT", "VCC", "V+", "1", "TERMINAL_1"):
            return "VCC", "SUPPLY", None
        if term_up in ("NEG", "MINUS", "-", "GND", "0V"):
            return "GND", "GND", None
        return f"VCC.{term_up}", "SUPPLY", None

    if comp_up in _GND_NAMES:
        return "GND", "GND", None

    if comp_up == ic_id.upper():
        m = re.fullmatch(r"(?:PIN_?)?([1-8])", term_up)
        if not m:
            return None, None, f"Unrecognized IC pin terminal '{node}' (expected pin_1..pin_8)."
        return f"{ic_id.upper()}.PIN_{m.group(1)}", "IC", None

    if comp_up in passive_ids:
        if term_up in _PASSIVE_TERMINAL_1:
            pol = "POS" if term_up in _POLARIZED_POS else None
            return f"{comp_up}.T1", comp_up, pol
        if term_up in _PASSIVE_TERMINAL_2:
            pol = "NEG" if term_up in _POLARIZED_NEG else None
            return f"{comp_up}.T2", comp_up, pol
        return None, None, f"Ambiguous passive terminal '{node}' (use terminal_1/terminal_2 or pos/neg)."

    return f"{comp_up}.{term_up}", comp_up, None


def validate_ne555_astable_connections(
    circuit: CircuitModel,
) -> NE555TopologyValidationResult:
    """Deterministically validate standard NE555 astable connections over explicit terminals."""
    ic_id, ra_id, rb_id, c1_id, c2_id = _identify_ne555_components(circuit)
    passive_ids = {
        p.upper() for p in (ra_id, rb_id, c1_id, c2_id) if p is not None
    }

    observed_conns: list[str] = []
    assumed_conns: list[str] = []
    confirmed_conns: list[str] = []
    ambiguous_conns: list[str] = []
    incorrect_conns: list[str] = []
    missing_conns: list[str] = []

    parent: dict[str, str] = {}
    polarity_nodes: dict[str, set[str]] = {}

    def find(x: str) -> str:
        parent.setdefault(x, x)
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a: str, b: str) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    def same_net(a: str, b: str) -> bool:
        return find(a) == find(b)

    for conn in circuit.connections:
        desc = f"{conn.from_node} -> {conn.to_node}"
        if conn.tag == ClaimTag.ASSUMED:
            assumed_conns.append(desc)
        elif conn.tag == ClaimTag.OBSERVED:
            observed_conns.append(desc)

        if circuit.confirmed_by_student and conn.tag != ClaimTag.ASSUMED:
            confirmed_conns.append(desc)

        src_canon, _, src_pol = _canonicalize_terminal(
            conn.from_node, ic_id=ic_id, passive_ids=passive_ids
        )
        dst_canon, _, dst_pol = _canonicalize_terminal(
            conn.to_node, ic_id=ic_id, passive_ids=passive_ids
        )

        if src_canon is None:
            ambiguous_conns.append(src_pol or f"Ambiguous connection source '{conn.from_node}'.")
            continue
        if dst_canon is None:
            ambiguous_conns.append(dst_pol or f"Ambiguous connection destination '{conn.to_node}'.")
            continue

        if src_pol in ("POS", "NEG"):
            polarity_nodes.setdefault(src_canon, set()).add(src_pol)
        if dst_pol in ("POS", "NEG"):
            polarity_nodes.setdefault(dst_canon, set()).add(dst_pol)

        union(src_canon, dst_canon)

    ic_up = ic_id.upper()
    pin1 = f"{ic_up}.PIN_1"
    pin2 = f"{ic_up}.PIN_2"
    pin4 = f"{ic_up}.PIN_4"
    pin5 = f"{ic_up}.PIN_5"
    pin6 = f"{ic_up}.PIN_6"
    pin7 = f"{ic_up}.PIN_7"
    pin8 = f"{ic_up}.PIN_8"

    # Incorrect connection checks
    if same_net("VCC", "GND"):
        incorrect_conns.append("Direct short between VCC and GND.")
    if same_net(pin1, "VCC"):
        incorrect_conns.append("Pin 1 (GND) is connected to VCC.")
    if same_net(pin8, "GND"):
        incorrect_conns.append("Pin 8 (VCC) is connected to GND.")
    if same_net(pin4, "GND"):
        incorrect_conns.append("Pin 4 (RESET) is tied to GND instead of VCC.")
    if same_net(pin7, "VCC") or same_net(pin7, "GND"):
        incorrect_conns.append("Pin 7 (DISCH) is shorted directly to a supply rail.")
    if same_net(pin2, "VCC") or same_net(pin2, "GND"):
        incorrect_conns.append("Pin 2 (TRIG) is shorted directly to a supply rail.")
    if same_net(pin6, "VCC") or same_net(pin6, "GND"):
        incorrect_conns.append("Pin 6 (THRES) is shorted directly to a supply rail.")

    for comp_id in (ra_id, rb_id, c1_id, c2_id):
        if comp_id is not None:
            t1 = f"{comp_id.upper()}.T1"
            t2 = f"{comp_id.upper()}.T2"
            if same_net(t1, t2):
                incorrect_conns.append(f"Component {comp_id} has both terminals shorted to the same node.")

    # Helper to check a 2-terminal passive bridges net_a and net_b
    def bridges(comp_id: Optional[str], net_a: str, net_b: str) -> tuple[bool, Optional[str], Optional[str]]:
        if comp_id is None:
            return False, None, None
        t1 = f"{comp_id.upper()}.T1"
        t2 = f"{comp_id.upper()}.T2"
        if same_net(t1, net_a) and same_net(t2, net_b):
            return True, t1, t2
        if same_net(t1, net_b) and same_net(t2, net_a):
            return True, t2, t1
        return False, None, None

    # Check 8 standard NE555 astable connections
    if not same_net(pin8, "VCC"):
        missing_conns.append("Missing connection: Pin 8 (VCC) -> VCC.")
    if not same_net(pin4, "VCC"):
        missing_conns.append("Missing connection: Pin 4 (RESET) -> VCC.")
    if not same_net(pin1, "GND"):
        missing_conns.append("Missing connection: Pin 1 (GND) -> GND.")

    if ra_id is None:
        missing_conns.append("Missing component/connection: R1 between VCC and Pin 7 (DISCH).")
    else:
        ok_ra, _, _ = bridges(ra_id, "VCC", pin7)
        if not ok_ra:
            missing_conns.append(f"Missing connection: {ra_id} between VCC and Pin 7 (DISCH).")

    pin2_6_tied = same_net(pin2, pin6)
    if not pin2_6_tied:
        missing_conns.append("Missing connection: Pin 2 (TRIG) tied to Pin 6 (THRES).")

    if rb_id is None:
        missing_conns.append("Missing component/connection: R2 between Pin 7 (DISCH) and Pin 2/Pin 6 node.")
    else:
        ok_rb_6, _, _ = bridges(rb_id, pin7, pin6)
        ok_rb_2, _, _ = bridges(rb_id, pin7, pin2)
        if not (ok_rb_6 or ok_rb_2):
            missing_conns.append(
                f"Missing connection: {rb_id} between Pin 7 (DISCH) and the combined Pin 2/Pin 6 node."
            )

    if c1_id is None:
        missing_conns.append("Missing component/connection: C1 between Pin 2/Pin 6 node and GND.")
    else:
        ok_c1_6, node_high, node_low = bridges(c1_id, pin6, "GND")
        if not ok_c1_6:
            ok_c1_2, node_high, node_low = bridges(c1_id, pin2, "GND")
            ok_c1 = ok_c1_2
        else:
            ok_c1 = True
        if not ok_c1:
            missing_conns.append(
                f"Missing connection: {c1_id} between the combined Pin 2/Pin 6 node and GND."
            )
        elif node_high and node_low:
            if "NEG" in polarity_nodes.get(node_high, set()) or "POS" in polarity_nodes.get(node_low, set()):
                incorrect_conns.append(
                    f"Reversed polarity on {c1_id}: negative terminal must connect to GND and positive terminal to Pin 2/Pin 6."
                )

    if c2_id is None:
        missing_conns.append("Missing component/connection: Pin 5 (CONT) -> C2 -> GND.")
    else:
        ok_c2, c2_high, c2_low = bridges(c2_id, pin5, "GND")
        if not ok_c2:
            missing_conns.append(f"Missing connection: {c2_id} between Pin 5 (CONT) and GND.")
        elif c2_high and c2_low:
            if "NEG" in polarity_nodes.get(c2_high, set()) or "POS" in polarity_nodes.get(c2_low, set()):
                incorrect_conns.append(
                    f"Reversed polarity on {c2_id}: negative terminal must connect to GND."
                )

    verified = (
        circuit.confirmed_by_student
        and len(missing_conns) == 0
        and len(incorrect_conns) == 0
        and len(ambiguous_conns) == 0
        and len(assumed_conns) == 0
    )

    return NE555TopologyValidationResult(
        topology_verified=verified,
        missing_connections=missing_conns,
        incorrect_connections=incorrect_conns,
        ambiguous_connections=ambiguous_conns,
        observed_connections=observed_conns,
        assumed_connections=assumed_conns,
        confirmed_connections=confirmed_conns,
    )
