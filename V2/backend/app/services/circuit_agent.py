import json
import logging
import re
from typing import Any, Callable, Optional

from google import genai
from google.genai import types

from app.core.config import Settings, get_settings
from app.models.knowledge import (
    AgentDiagnosisResult,
    AgentToolCallRecord,
    Citation,
    KnowledgeSourceType,
)
from app.models.session import DiagnosticSession
from app.reference_packs.ne555_astable import NE555_DATASHEET_REF
from app.services.agent_tools import AgentToolError, AgentToolkit
from app.services.ai_usage import (
    AIProviderUnavailableError,
    AIQuotaExceededError,
    AIRateLimitError,
    AIUsageStoreUnavailableError,
    UsageTracker,
    call_with_bounded_retry,
    scoped_usage_user,
)
from app.services.gemini_service import (
    GeminiConfigurationError,
    GeminiTimeoutError,
    _default_client_factory,
)
from app.services.rag_service import EmbeddingUnavailableError, RAGService
from app.services.rate_limit import RateLimiter
from app.services.session_store import SessionNotFoundError, SessionStore

logger = logging.getLogger(__name__)

MAX_TOOL_CALLS_PER_QUESTION = 4
MAX_MODEL_ROUND_TRIPS = 2

_AGENT_SYSTEM_INSTRUCTION = """You are Circuit Doctor, a controlled electronics diagnostic assistant for engineering students.

RULES:
1. Only use facts returned by your tools or present in the current circuit summary.
2. Never invent component values, supply voltages, datasheet limits, or PDF page numbers.
3. For NE555 timing math, pin validation, or measurement comparisons, always call the deterministic tools rather than doing mental arithmetic.
4. For datasheet facts, call search_component_knowledge and cite only the returned sources.
5. If required circuit values (such as VCC, R1, R2, or C1) are missing, ask a clear, short clarification question instead of guessing.
6. Keep explanations simple, accurate, and beginner-friendly.
"""

_PDF_PAGE_REF_PATTERN = re.compile(r"\b(?:p\.|page)\s*(\d+)\b", re.IGNORECASE)


def _deduplicate_citations(citations: list[Citation]) -> list[Citation]:
    seen: set[tuple[str, str, Optional[int], Optional[str]]] = set()
    unique: list[Citation] = []
    for c in citations:
        key = (c.source_type.value, c.doc_id, c.page_number, c.section)
        if key not in seen:
            seen.add(key)
            unique.append(c)
    return unique


def _sanitize_unverified_page_refs(answer: str, verified_citations: list[Citation]) -> str:
    """Neutralize PDF page numbers not backed by verified PDF or structured-reference citations."""
    allowed_pages = {
        c.page_number
        for c in verified_citations
        if c.source_type == KnowledgeSourceType.PDF and c.page_number is not None
    }
    if any(
        c.source_type == KnowledgeSourceType.STRUCTURED_REFERENCE
        and c.document_number == NE555_DATASHEET_REF.document_number
        for c in verified_citations
    ):
        for match in re.finditer(r"\bpage\s+(\d+)\b", NE555_DATASHEET_REF.page_note, re.IGNORECASE):
            allowed_pages.add(int(match.group(1)))

    def _replace(match: re.Match[str]) -> str:
        page_num = int(match.group(1))
        if page_num in allowed_pages:
            return match.group(0)
        return "(unverified page reference omitted)"

    return _PDF_PAGE_REF_PATTERN.sub(_replace, answer)


class CircuitDiagnosisAgent:
    """Controlled Gemini function-calling agent backed by RAG and deterministic tools."""

    def __init__(
        self,
        *,
        settings: Optional[Settings] = None,
        session_store: SessionStore,
        rag_service: Optional[RAGService] = None,
        usage_tracker: Optional[UsageTracker] = None,
        rate_limiter: Optional[RateLimiter] = None,
        client_factory: Optional[Callable[[str, float], Any]] = None,
    ) -> None:
        if (
            rag_service is not None
            and usage_tracker is not None
            and getattr(rag_service, "usage_tracker", None) is None
        ):
            raise AIUsageStoreUnavailableError(
                "RAGService must share a usage_tracker when CircuitDiagnosisAgent enforces AI quotas."
            )
        self._settings = settings or get_settings()
        self._store = session_store
        self._rag = rag_service
        self._usage_tracker = usage_tracker
        self._rate_limiter = rate_limiter
        self._client_factory = client_factory or _default_client_factory
        self._toolkit = AgentToolkit(session_store=session_store, rag_service=rag_service)

    @staticmethod
    def _authorize_session(session: DiagnosticSession, owner_id: Optional[str]) -> str:
        clean_actor = (owner_id or "").strip()
        clean_owner = (session.owner_id or "").strip()
        if not clean_actor or not clean_owner or clean_owner != clean_actor:
            raise SessionNotFoundError("Session not found.")
        return clean_actor

    def _deterministic_fallback(
        self,
        *,
        session: DiagnosticSession,
        owner_id: str,
        reason: str,
        existing_citations: list[Citation],
        tool_records: list[AgentToolCallRecord],
        round_trips: int,
    ) -> AgentDiagnosisResult:
        circuit = session.confirmed_circuit or session.detected_circuit
        topo_var = f"{circuit.topology} {circuit.variant}".lower()
        if "ne555" in topo_var or "555" in topo_var:
            try:
                pin_res, pin_cits = self._toolkit.execute_tool(
                    "check_pin_connections",
                    {"session_id": session.session_id},
                    session_id=session.session_id,
                    owner_id=owner_id,
                )
                tool_records.append(
                    AgentToolCallRecord(
                        tool_name="check_pin_connections",
                        arguments={"session_id": session.session_id},
                        succeeded=True,
                    )
                )
                all_citations = _deduplicate_citations(existing_citations + pin_cits)
                missing = pin_res.get("missing_connections") or []
                invalid = pin_res.get("invalid_connections") or []
                parts = [f"AI explanation is currently unavailable ({reason})."]
                if circuit.vcc_volts is None:
                    parts.append("Supply voltage (VCC) is missing; please provide VCC to check pin voltages.")
                elif pin_res.get("is_valid_ne555_astable"):
                    parts.append("Deterministic check: NE555 astable pin connections are valid.")
                else:
                    if missing:
                        parts.append(f"Missing connections: {', '.join(missing[:3])}.")
                    if invalid:
                        parts.append(f"Invalid connections: {', '.join(invalid[:3])}.")
                return AgentDiagnosisResult(
                    answer=" ".join(parts),
                    citations=all_citations,
                    tool_calls=tool_records,
                    round_trips=round_trips,
                    needs_clarification=circuit.vcc_volts is None,
                    fallback_used=True,
                    unavailable_reason=reason,
                )
            except Exception:
                pass

        return AgentDiagnosisResult(
            answer=(
                f"AI explanation is currently unavailable ({reason}). "
                "You can continue using the deterministic circuit checks and measurements."
            ),
            citations=_deduplicate_citations(existing_citations),
            tool_calls=tool_records,
            round_trips=round_trips,
            needs_clarification=False,
            fallback_used=True,
            unavailable_reason=reason,
        )

    def answer_question(
        self,
        *,
        session_id: str,
        question: str,
        owner_id: Optional[str],
    ) -> AgentDiagnosisResult:
        """Answer a student question with bounded Gemini tool calls and verified citations."""
        clean_question = (question or "").strip()
        if not clean_question:
            raise ValueError("Question cannot be empty.")

        session = self._store.get(session_id)
        actor_id = self._authorize_session(session, owner_id)

        if self._rate_limiter is not None:
            self._rate_limiter.check_and_consume(user_id=actor_id, action="agent_ask")

        tool_records: list[AgentToolCallRecord] = []
        verified_citations: list[Citation] = []
        round_trips = 0

        if not self._settings.gemini_api_key:
            return self._deterministic_fallback(
                session=session,
                owner_id=actor_id,
                reason="AI service is not configured",
                existing_citations=verified_citations,
                tool_records=tool_records,
                round_trips=0,
            )

        circuit = session.confirmed_circuit or session.detected_circuit
        session_brief = (
            f"Session ID: {session.session_id}\n"
            f"Circuit: {circuit.topology} (variant: {circuit.variant}, "
            f"VCC: {circuit.vcc_volts if circuit.vcc_volts is not None else 'Unknown'})\n"
            f"Missing info: {', '.join(circuit.missing_info) if circuit.missing_info else 'None'}\n"
            f"Student question: {clean_question}"
        )

        contents: list[Any] = [session_brief]
        client = self._client_factory(
            self._settings.gemini_api_key,
            self._settings.gemini_timeout_seconds,
        )
        afc_disable = (
            types.AutomaticFunctionCallingConfig(disable=True)
            if hasattr(types, "AutomaticFunctionCallingConfig")
            else None
        )

        def _call_model(with_tools: bool) -> Any:
            cfg_kwargs: dict[str, Any] = {
                "system_instruction": _AGENT_SYSTEM_INSTRUCTION,
                "max_output_tokens": self._settings.gemini_max_output_tokens,
            }
            if afc_disable is not None:
                cfg_kwargs["automatic_function_calling"] = afc_disable
            if with_tools:
                cfg_kwargs["tools"] = [self._toolkit.get_gemini_tool()]
                cfg_kwargs["tool_config"] = types.ToolConfig(
                    function_calling_config=types.FunctionCallingConfig(mode="AUTO")
                )
            else:
                cfg_kwargs["tool_config"] = types.ToolConfig(
                    function_calling_config=types.FunctionCallingConfig(mode="NONE")
                )

            with scoped_usage_user(actor_id):
                return call_with_bounded_retry(
                    lambda: client.models.generate_content(
                        model=self._settings.gemini_model_id,
                        contents=contents,
                        config=types.GenerateContentConfig(**cfg_kwargs),
                    ),
                    provider="gemini",
                    model_id=self._settings.gemini_model_id,
                    operation="agent_diagnosis",
                    automatic_continuation=False,
                    tracker=self._usage_tracker,
                    max_retries=self._settings.max_ai_retries,
                    max_retry_delay_seconds=self._settings.max_retry_delay_seconds,
                )

        try:
            # Round trip 1 (with tools)
            round_trips = 1
            resp1 = _call_model(with_tools=True)
            fn_calls = list(getattr(resp1, "function_calls", None) or [])

            if not fn_calls:
                raw_text = (getattr(resp1, "text", None) or "").strip()
                if not raw_text:
                    return self._deterministic_fallback(
                        session=session,
                        owner_id=actor_id,
                        reason="AI returned an empty response",
                        existing_citations=verified_citations,
                        tool_records=tool_records,
                        round_trips=round_trips,
                    )
                safe_text = _sanitize_unverified_page_refs(raw_text, verified_citations)
                needs_clarification = (
                    circuit.vcc_volts is None and "?" in safe_text
                ) or bool(circuit.missing_info and "?" in safe_text)
                return AgentDiagnosisResult(
                    answer=safe_text,
                    citations=[],
                    tool_calls=tool_records,
                    round_trips=round_trips,
                    needs_clarification=needs_clarification,
                )

            # Execute up to MAX_TOOL_CALLS_PER_QUESTION manually
            if len(fn_calls) > MAX_TOOL_CALLS_PER_QUESTION:
                logger.warning(
                    "Agent tool-call limit reached: requested=%s max=%s; excess calls ignored.",
                    len(fn_calls),
                    MAX_TOOL_CALLS_PER_QUESTION,
                )
            tool_response_parts: list[types.Part] = []
            for call in fn_calls[:MAX_TOOL_CALLS_PER_QUESTION]:
                t_name = str(getattr(call, "name", "") or "")
                t_args = dict(getattr(call, "args", None) or {})
                try:
                    with scoped_usage_user(actor_id):
                        output, cits = self._toolkit.execute_tool(
                            t_name,
                            t_args,
                            session_id=session.session_id,
                            owner_id=actor_id,
                        )
                    verified_citations.extend(cits)
                    tool_records.append(
                        AgentToolCallRecord(
                            tool_name=t_name,
                            arguments=t_args,
                            succeeded=True,
                        )
                    )
                    tool_response_parts.append(
                        types.Part.from_function_response(name=t_name, response=output)
                    )
                except (AgentToolError, SessionNotFoundError, EmbeddingUnavailableError) as exc:
                    tool_records.append(
                        AgentToolCallRecord(
                            tool_name=t_name,
                            arguments=t_args,
                            succeeded=False,
                            error=str(exc),
                        )
                    )
                    tool_response_parts.append(
                        types.Part.from_function_response(
                            name=t_name or "unknown_tool",
                            response={"error": str(exc)},
                        )
                    )

            # Append model tool-call turn and tool responses for Round Trip 2 (final synthesis)
            candidates = getattr(resp1, "candidates", None) or []
            if candidates and getattr(candidates[0], "content", None) is not None:
                contents.append(candidates[0].content)
            contents.append(types.Content(role="user", parts=tool_response_parts))

            round_trips = 2
            resp2 = _call_model(with_tools=False)
            final_text = (getattr(resp2, "text", None) or "").strip()
            if not final_text:
                return self._deterministic_fallback(
                    session=session,
                    owner_id=actor_id,
                    reason="AI returned an empty synthesis response",
                    existing_citations=verified_citations,
                    tool_records=tool_records,
                    round_trips=round_trips,
                )

            deduped_cits = _deduplicate_citations(verified_citations)
            safe_final = _sanitize_unverified_page_refs(final_text, deduped_cits)
            needs_clarification = (
                circuit.vcc_volts is None and "?" in safe_final
            ) or bool(circuit.missing_info and "?" in safe_final)

            return AgentDiagnosisResult(
                answer=safe_final,
                citations=deduped_cits,
                tool_calls=tool_records,
                round_trips=round_trips,
                needs_clarification=needs_clarification,
            )

        except (
            AIQuotaExceededError,
            AIRateLimitError,
            AIProviderUnavailableError,
            AIUsageStoreUnavailableError,
            GeminiTimeoutError,
            GeminiConfigurationError,
        ) as exc:
            return self._deterministic_fallback(
                session=session,
                owner_id=actor_id,
                reason=str(exc),
                existing_citations=verified_citations,
                tool_records=tool_records,
                round_trips=round_trips,
            )
        except Exception as exc:
            msg = str(exc).lower()
            reason = (
                "Gemini request timed out"
                if isinstance(exc, TimeoutError) or "timeout" in msg or "timed out" in msg
                else f"Gemini error ({type(exc).__name__})"
            )
            logger.warning("CircuitDiagnosisAgent failed: exc=%s", type(exc).__name__)
            return self._deterministic_fallback(
                session=session,
                owner_id=actor_id,
                reason=reason,
                existing_citations=verified_citations,
                tool_records=tool_records,
                round_trips=round_trips,
            )
