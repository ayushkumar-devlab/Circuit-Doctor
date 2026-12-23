import json
import math
import re
from typing import Any, Optional, Union

from pydantic import ValidationError

from app.models.circuit import (
    CircuitConnection,
    CircuitModel,
    ClaimTag,
    ComponentSpec,
)
from app.models.perception import (
    CircuitPerceptionResponse,
    ConnectionVisibility,
)


class PerceptionValidationError(ValueError):
    """Raised when Gemini perception output is malformed or structurally invalid."""


def _require_finite(value: float, name: str) -> None:
    if not math.isfinite(value):
        raise PerceptionValidationError(f"{name} must be finite (got {value}).")


_SUPPLY_NAMES: frozenset[str] = frozenset(
    {"VCC", "V1", "SUPPLY", "PSU", "BATTERY", "POWER", "POWER_SUPPLY", "VIN"}
)


def _extract_detected_variant(perception: CircuitPerceptionResponse) -> str:
    """Return explicitly observed IC variant (e.g. NE555) or 'Unknown' without guessing."""
    for comp in perception.components:
        candidates = [comp.visible_label or "", comp.component_type or "", comp.component_id or ""]
        for text in candidates:
            if re.search(r"\bNE555[A-Z0-9]*\b", text.upper()):
                return "NE555"
    return "Unknown"


def _extract_detected_vcc(perception: CircuitPerceptionResponse) -> Optional[float]:
    """Return explicitly perceived supply voltage in Volts if within (0, 50], else None."""
    for comp in perception.components:
        id_up = comp.component_id.strip().upper()
        type_up = comp.component_type.strip().upper().replace(" ", "_")
        if id_up in _SUPPLY_NAMES or type_up in _SUPPLY_NAMES:
            if comp.interpreted_value is None or not math.isfinite(comp.interpreted_value):
                continue
            unit_l = (comp.unit or "V").strip().lower()
            if unit_l == "mv":
                val_v = float(comp.interpreted_value) / 1000.0
            elif unit_l == "v":
                val_v = float(comp.interpreted_value)
            else:
                continue
            if 0.0 < val_v <= 50.0:
                return val_v
    return None


def validate_and_convert_perception(
    raw_output: Union[str, dict[str, Any], CircuitPerceptionResponse],
) -> tuple[CircuitPerceptionResponse, CircuitModel]:
    """Parse and validate Gemini perception output into an unconfirmed CircuitModel.

    Preserves OBSERVED vs ASSUMED tags, rejects invalid component references,
    preserves ambiguous/unverifiable connections without confirming them,
    and always returns confirmed_by_student=False.
    """
    if isinstance(raw_output, str):
        text = raw_output.strip()
        if not text:
            raise PerceptionValidationError("Gemini returned an empty response.")
        try:
            payload: Any = json.loads(text)
        except json.JSONDecodeError as exc:
            raise PerceptionValidationError(f"Malformed JSON from Gemini: {exc}") from exc
    else:
        payload = raw_output

    try:
        perception = CircuitPerceptionResponse.model_validate(payload)
    except ValidationError as exc:
        raise PerceptionValidationError(f"Schema validation failed: {exc}") from exc

    _require_finite(perception.overall_confidence, "overall_confidence")
    _require_finite(perception.topology.confidence, "topology.confidence")

    seen_ids: set[str] = set()
    components: list[ComponentSpec] = []

    for comp in perception.components:
        _require_finite(comp.confidence, f"component {comp.component_id} confidence")
        if comp.interpreted_value is not None:
            _require_finite(
                comp.interpreted_value, f"component {comp.component_id} interpreted_value"
            )
        if comp.component_id in seen_ids:
            raise PerceptionValidationError(
                f"Duplicate component_id '{comp.component_id}' in perception output."
            )
        seen_ids.add(comp.component_id)

        components.append(
            ComponentSpec(
                name=comp.component_id,
                kind=comp.component_type,
                value=comp.interpreted_value,
                unit=comp.unit,
                confidence=comp.confidence,
                tag=comp.classification,
            )
        )

    connections: list[CircuitConnection] = []
    missing_info = list(perception.missing_information)

    for conn in perception.connections:
        _require_finite(conn.confidence, "connection confidence")
        if conn.source_component_id not in seen_ids:
            raise PerceptionValidationError(
                f"Connection references unknown source_component_id '{conn.source_component_id}'."
            )
        if conn.destination_component_id not in seen_ids:
            raise PerceptionValidationError(
                f"Connection references unknown destination_component_id '{conn.destination_component_id}'."
            )

        # Ambiguous or unverifiable connections must never be treated as OBSERVED/confirmed
        effective_tag = (
            conn.classification
            if conn.visibility == ConnectionVisibility.CLEARLY_VISIBLE
            else ClaimTag.ASSUMED
        )
        note_prefix = (
            ""
            if conn.visibility == ConnectionVisibility.CLEARLY_VISIBLE
            else f"[{conn.visibility.value.upper()}] "
        )
        connections.append(
            CircuitConnection(
                from_node=f"{conn.source_component_id}.{conn.source_terminal}",
                to_node=f"{conn.destination_component_id}.{conn.destination_terminal}",
                tag=effective_tag,
                notes=f"{note_prefix}{conn.evidence}",
            )
        )
        if conn.visibility == ConnectionVisibility.UNVERIFIABLE:
            missing_info.append(
                f"Unverifiable connection: {conn.source_component_id}.{conn.source_terminal} "
                f"-> {conn.destination_component_id}.{conn.destination_terminal}"
            )

    circuit_model = CircuitModel(
        topology=perception.topology.proposed_type,
        variant=_extract_detected_variant(perception),
        vcc_volts=_extract_detected_vcc(perception),
        components=components,
        connections=connections,
        missing_info=missing_info,
        confirmed_by_student=False,
    )
    return perception, circuit_model
