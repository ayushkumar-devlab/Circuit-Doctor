import json
import logging
import math
from typing import Any, Callable, Optional

from google import genai
from google.genai import types
from pydantic import ValidationError

from app.core.config import SUPPORTED_AI_PROVIDERS, Settings, get_settings
from app.models.circuit import CircuitModel
from app.models.diagnostic import (
    FollowUpDiagnosisResponse,
    InitialDiagnosisResponse,
    ProposedTestPlan,
)
from app.models.hypothesis import Hypothesis, HypothesisUpdateProposal
from app.models.observation import ComparisonVerdict, MeasurementInput
from app.models.session import TestStep
from app.prompts.diagnostic_templates import (
    DIAGNOSTIC_SYSTEM_INSTRUCTION,
    build_followup_diagnosis_prompt,
    build_initial_diagnosis_prompt,
)
from app.reference_packs.ne555_astable import (
    NE555_DATASHEET_REF,
    NE555_LIMITS,
    NE555_PINS,
    calculate_ne555_astable,
    expected_pin_voltage_astable,
    validate_ne555_astable_connections,
)
from app.services.analyser import normalize_capacitance_f, normalize_resistance_ohm
from app.services.gemini_service import (
    GeminiConfigurationError,
    GeminiServiceError,
    GeminiTimeoutError,
    _default_client_factory,
)
from app.services.groq_service import GroqService, _default_groq_client_factory

logger = logging.getLogger(__name__)


class DiagnosticValidationError(ValueError):
    """Raised when AI diagnostic proposals fail structural or grounding checks."""


def _is_ne555_astable(circuit: CircuitModel) -> bool:
    topo = circuit.topology.strip().lower()
    var = circuit.variant.strip().lower()
    return ("ne555" in topo or "ne555" in var) and "astable" in topo


def _extract_ne555_reference_facts(circuit: CircuitModel) -> Optional[str]:
    """Return verified NE555 astable reference facts if and only if confirmed circuit matches."""
    if not _is_ne555_astable(circuit):
        return None

    facts: dict[str, Any] = {
        "datasheet": NE555_DATASHEET_REF.model_dump(mode="json"),
        "limits": NE555_LIMITS.model_dump(mode="json"),
        "pins": {
            str(num): pin.model_dump(mode="json") for num, pin in NE555_PINS.items()
        },
    }

    if circuit.vcc_volts is not None:
        pin_expectations = {}
        for p in (1, 4, 5, 8):
            val, note = expected_pin_voltage_astable(
                p,
                circuit.vcc_volts,
                topology=circuit.topology,
                confirmed_by_student=circuit.confirmed_by_student,
            )
            pin_expectations[str(p)] = {"expected_v": val, "note": note}
        facts["expected_dc_pin_voltages"] = pin_expectations

    facts["connection_validation"] = validate_ne555_astable_connections(
        circuit
    ).model_dump(mode="json")

    return json.dumps(facts, indent=2)


def _resolve_supply_tolerance_pct(circuit: CircuitModel) -> Optional[float]:
    """Return explicitly provided supply voltage tolerance %, or None if unjustified."""
    if circuit.vcc_tolerance_pct is not None:
        if math.isfinite(circuit.vcc_tolerance_pct) and 0.0 <= circuit.vcc_tolerance_pct < 100.0:
            return float(circuit.vcc_tolerance_pct)
        return None
    for comp in circuit.components:
        if comp.name.strip().upper() in ("VCC", "V1", "SUPPLY", "PSU", "BATTERY"):
            if comp.tolerance_pct is not None and math.isfinite(comp.tolerance_pct) and 0.0 <= comp.tolerance_pct < 100.0:
                return float(comp.tolerance_pct)
    return None


def _infer_non_numeric_or_unit_expectation(
    plan: ProposedTestPlan,
) -> Optional[tuple[str, Optional[float], Optional[str], Optional[float], Optional[float], Optional[float], Optional[str]]]:
    """Infer unit/expectation for continuity, resistance, or current tests without fabricating values."""
    q = (plan.quantity or "").strip().lower()
    obj = plan.objective.strip().lower()
    inst = plan.instrument.strip().lower()
    combined = f"{q} {obj} {inst}"

    if "continuity" in combined:
        return "CONTINUITY", None, "CONTINUITY", None, None, 0.0, "Discrete continuity check."
    if q in ("resistance", "ohm", "ohms") or "resistance" in inst or "ohm" in q:
        return "Unknown", None, "Ohm", None, None, None, None
    if q in ("current", "ma", "a") or "ammeter" in inst or "current" in q:
        return "Unknown", None, "mA", None, None, None, None
    return None


def _compute_backend_test_expectation(
    circuit: CircuitModel,
    plan: ProposedTestPlan,
) -> tuple[str, Optional[float], Optional[str], Optional[float], Optional[float], Optional[float], Optional[str]]:
    """Derive deterministic expected value and tolerance strictly from verified backend packs."""
    inferred = _infer_non_numeric_or_unit_expectation(plan)
    if inferred is not None and inferred[2] == "CONTINUITY":
        return inferred

    if not _is_ne555_astable(circuit):
        return inferred if inferred is not None else ("Unknown", None, None, None, None, None, None)

    # 1. Pin DC voltage expectation when pin_number is specified, VCC is known, and supply tolerance is explicitly justified
    if plan.pin_number is not None and plan.pin_number in NE555_PINS and circuit.vcc_volts is not None:
        exp_v, _ = expected_pin_voltage_astable(
            plan.pin_number,
            circuit.vcc_volts,
            topology=circuit.topology,
            confirmed_by_student=circuit.confirmed_by_student,
        )
        supply_tol_pct = _resolve_supply_tolerance_pct(circuit)
        if exp_v is not None and supply_tol_pct is not None:
            just = (
                f"Confirmed supply voltage {circuit.vcc_volts:.3g} V with explicit "
                f"±{supply_tol_pct}% supply tolerance (NE555 pin {plan.pin_number} reference)."
            )
            return f"{exp_v:.3g} V", exp_v, "V", None, None, supply_tol_pct, just

    # 2. Frequency expectation if RA, RB, C are all present with units and justified tolerances in confirmed circuit
    if plan.quantity and plan.quantity.strip().lower() in ("frequency", "freq", "hz"):
        comp_map = {c.name.strip().upper(): c for c in circuit.components}
        ra = comp_map.get("RA") or comp_map.get("R1")
        rb = comp_map.get("RB") or comp_map.get("R2")
        cap = comp_map.get("C") or comp_map.get("C1")
        if ra and rb and cap and ra.value and ra.unit and rb.value and rb.unit and cap.value and cap.unit:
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
                if timing.frequency_min_hz is not None and timing.tolerance_justification:
                    return (
                        f"{timing.frequency_hz:.4g} Hz",
                        timing.frequency_hz,
                        "Hz",
                        timing.frequency_min_hz,
                        timing.frequency_max_hz,
                        None,
                        timing.tolerance_justification,
                    )
            except ValueError:
                pass

    return inferred if inferred is not None else ("Unknown", None, None, None, None, None, None)


def _build_verified_test_step(
    circuit: CircuitModel,
    plan: ProposedTestPlan,
    valid_hypothesis_ids: set[str],
) -> TestStep:
    for hid in plan.investigates_hypothesis_ids:
        if hid not in valid_hypothesis_ids:
            raise DiagnosticValidationError(
                f"Test '{plan.test_id}' references unknown hypothesis_id '{hid}'."
            )

    if _is_ne555_astable(circuit) and plan.pin_number is not None:
        if plan.pin_number not in NE555_PINS:
            raise DiagnosticValidationError(
                f"Test '{plan.test_id}' references invalid NE555 pin {plan.pin_number} (must be 1..8)."
            )

    (
        exp_text,
        exp_num,
        exp_unit,
        exp_min,
        exp_max,
        tol_pct,
        tol_just,
    ) = _compute_backend_test_expectation(circuit, plan)

    return TestStep(
        test_id=plan.test_id,
        objective=plan.objective,
        instrument=plan.instrument,
        test_point=plan.test_point,
        procedure=plan.procedure,
        expected_result_text=exp_text,
        expected_numeric=exp_num,
        expected_unit=exp_unit,
        expected_min=exp_min,
        expected_max=exp_max,
        tolerance_pct=tol_pct,
        tolerance_justification=tol_just,
        safety=plan.safety,
        investigates_hypothesis_ids=plan.investigates_hypothesis_ids,
        repeat_reason=plan.repeat_reason if plan.is_repeat else None,
        completed=False,
    )


class DiagnosticService:
    """Structured diagnostic reasoning (Gemini default or experimental Groq)."""

    def __init__(
        self,
        settings: Optional[Settings] = None,
        client_factory: Optional[Callable[[str, float], Any]] = None,
        groq_client_factory: Optional[Callable[[str, float], Any]] = None,
        usage_tracker: Optional[Any] = None,
    ) -> None:
        self._settings = settings or get_settings()
        self._client_factory = client_factory or _default_client_factory
        self._groq_client_factory = groq_client_factory or _default_groq_client_factory
        self._usage_tracker = usage_tracker

    def _call_structured(
        self,
        user_prompt: str,
        schema: type[Any],
        *,
        operation: str = "diagnostic",
    ) -> Any:
        provider = (self._settings.ai_provider or "gemini").strip().lower()
        if provider not in SUPPORTED_AI_PROVIDERS:
            raise GeminiConfigurationError(
                f"Unsupported AI_PROVIDER '{self._settings.ai_provider}'. "
                f"Expected one of: {', '.join(SUPPORTED_AI_PROVIDERS)}."
            )

        if provider == "groq":
            groq_svc = GroqService(
                settings=self._settings,
                client_factory=self._groq_client_factory,
                usage_tracker=self._usage_tracker,
            )
            raw_payload = groq_svc.generate_structured_json(
                system_instruction=DIAGNOSTIC_SYSTEM_INSTRUCTION,
                user_prompt=user_prompt,
                schema=schema,
                schema_name=schema.__name__.lower(),
            )
        else:
            if not self._settings.gemini_api_key:
                raise GeminiConfigurationError("GEMINI_API_KEY environment variable is not set.")

            client = self._client_factory(
                self._settings.gemini_api_key,
                self._settings.gemini_timeout_seconds,
            )

            from app.services.ai_usage import (
                AIProviderUnavailableError,
                AIQuotaExceededError,
                AIRateLimitError,
                AIUsageStoreUnavailableError,
                _extract_http_status,
                _sanitize_provider_error_detail,
                call_with_bounded_retry,
            )

            try:
                response = call_with_bounded_retry(
                    lambda: client.interactions.create(
                        model=self._settings.gemini_model_id,
                        input=user_prompt,
                        system_instruction=DIAGNOSTIC_SYSTEM_INSTRUCTION,
                        generation_config={
                            "max_output_tokens": self._settings.gemini_max_output_tokens,
                        },
                        response_format={
                            "type": "text",
                            "mime_type": "application/json",
                            "schema": schema.model_json_schema(),
                        },
                        automatic_continuation=False,
                        store=False,
                    ),
                    provider="gemini",
                    model_id=self._settings.gemini_model_id,
                    operation=operation,
                    automatic_continuation=False,
                    tracker=self._usage_tracker,
                    max_retries=self._settings.max_ai_retries,
                    max_retry_delay_seconds=self._settings.max_retry_delay_seconds,
                )
            except (
                AIProviderUnavailableError,
                AIQuotaExceededError,
                AIRateLimitError,
                AIUsageStoreUnavailableError,
            ):
                raise
            except TimeoutError as exc:
                raise GeminiTimeoutError("Gemini diagnostic request timed out.") from exc
            except Exception as exc:
                msg = str(exc).lower()
                if "timeout" in msg or "timed out" in msg or "deadline" in msg:
                    raise GeminiTimeoutError("Gemini diagnostic request timed out.") from exc
                status_code = _extract_http_status(exc)
                detail = _sanitize_provider_error_detail(exc)
                logger.warning(
                    "Gemini diagnostic call failed: exc=%s status=%s detail=%s",
                    type(exc).__name__,
                    status_code or "unknown",
                    detail,
                )
                raise GeminiServiceError(
                    f"Gemini diagnostic request failed: {type(exc).__name__}"
                ) from exc

            raw_payload = getattr(response, "output_text", None)
            if not raw_payload:
                raw_payload = getattr(response, "parsed", None) or getattr(response, "text", None)

            if raw_payload is None or (isinstance(raw_payload, str) and not raw_payload.strip()):
                raise GeminiServiceError("Gemini diagnostic service returned an empty response.")

        try:
            if isinstance(raw_payload, str):
                return schema.model_validate_json(raw_payload)
            return schema.model_validate(raw_payload)
        except ValidationError as exc:
            raise DiagnosticValidationError(f"Invalid diagnostic schema: {exc}") from exc

    def generate_initial_diagnosis(
        self,
        *,
        problem_description: str,
        confirmed_circuit: CircuitModel,
    ) -> tuple[list[Hypothesis], TestStep, str]:
        """Propose initial hypotheses and first test, grounded in verified reference packs."""
        if not confirmed_circuit.confirmed_by_student:
            raise DiagnosticValidationError(
                "Circuit model must be confirmed before generating diagnosis."
            )

        ref_json = _extract_ne555_reference_facts(confirmed_circuit)
        prompt = build_initial_diagnosis_prompt(
            problem_description=problem_description,
            confirmed_circuit=confirmed_circuit,
            reference_facts_json=ref_json,
        )
        parsed: InitialDiagnosisResponse = self._call_structured(
            prompt, InitialDiagnosisResponse, operation="initial_diagnosis"
        )

        seen_hids: set[str] = set()
        hypotheses: list[Hypothesis] = []
        for prop in parsed.hypotheses:
            if not math.isfinite(prop.confidence):
                raise DiagnosticValidationError("Hypothesis confidence must be finite.")
            if prop.hypothesis_id in seen_hids:
                raise DiagnosticValidationError(
                    f"Duplicate hypothesis_id '{prop.hypothesis_id}'."
                )
            seen_hids.add(prop.hypothesis_id)
            hypotheses.append(
                Hypothesis(
                    id=prop.hypothesis_id,
                    title=prop.title,
                    evidence_summary=prop.evidence,
                    tag=prop.claim_tag,
                    status=prop.initial_status,
                    rationale=prop.why_investigate,
                )
            )

        first_test = _build_verified_test_step(
            confirmed_circuit, parsed.first_test, seen_hids
        )
        return hypotheses, first_test, parsed.diagnostic_notes

    def generate_followup_diagnosis(
        self,
        *,
        problem_description: str,
        confirmed_circuit: CircuitModel,
        hypotheses: list[Hypothesis],
        existing_tests: list[TestStep],
        latest_measurement: MeasurementInput,
        latest_verdict: ComparisonVerdict,
    ) -> tuple[list[HypothesisUpdateProposal], Optional[TestStep], str]:
        """Propose hypothesis updates and optional next test after a deterministic verdict."""
        ref_json = _extract_ne555_reference_facts(confirmed_circuit)
        prompt = build_followup_diagnosis_prompt(
            problem_description=problem_description,
            confirmed_circuit=confirmed_circuit,
            hypotheses=hypotheses,
            completed_tests=existing_tests,
            latest_measurement=latest_measurement,
            latest_verdict=latest_verdict,
            reference_facts_json=ref_json,
        )
        parsed: FollowUpDiagnosisResponse = self._call_structured(
            prompt, FollowUpDiagnosisResponse, operation="followup_diagnosis"
        )

        valid_hids = {h.id for h in hypotheses}
        proposals: list[HypothesisUpdateProposal] = []
        for upd in parsed.hypothesis_updates:
            if upd.hypothesis_id not in valid_hids:
                raise DiagnosticValidationError(
                    f"AI proposed update for unknown hypothesis_id '{upd.hypothesis_id}'."
                )
            proposals.append(
                HypothesisUpdateProposal(
                    hypothesis_id=upd.hypothesis_id,
                    proposed_status=upd.proposed_status,
                    reason=f"{upd.reasoning} (Evidence: {upd.evidence})"[:500],
                )
            )

        next_test: Optional[TestStep] = None
        if parsed.next_test is not None:
            next_test = _build_verified_test_step(
                confirmed_circuit, parsed.next_test, valid_hids
            )

        return proposals, next_test, parsed.diagnostic_notes
