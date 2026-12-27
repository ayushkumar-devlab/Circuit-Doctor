from fastapi import APIRouter, Depends, Request
from fastapi.concurrency import run_in_threadpool

from app.models.api import AgentAskRequest, AgentAskResponse
from app.models.knowledge import AgentToolCallRecord
from app.routes.sessions import _map_domain_error, get_current_user
from app.services.circuit_agent import CircuitDiagnosisAgent
from app.services.iap_auth import AuthenticatedUser

router = APIRouter(prefix="/api/v2/sessions", tags=["agent"])


def get_circuit_agent(request: Request) -> CircuitDiagnosisAgent:
    return request.app.state.circuit_agent


def _sanitize_tool_call_error(tool_name: str) -> str:
    if tool_name == "search_component_knowledge":
        return "Reference knowledge lookup is currently unavailable."
    if tool_name in (
        "analyze_circuit",
        "check_pin_connections",
        "calculate_555_timing",
        "compare_student_observation",
    ):
        return "This circuit check could not be completed with the provided inputs."
    return "Requested check is not available."


def _sanitize_tool_calls(
    records: list[AgentToolCallRecord],
) -> list[AgentToolCallRecord]:
    sanitized: list[AgentToolCallRecord] = []
    for tc in records:
        if tc.error is None and tc.succeeded:
            sanitized.append(tc)
        else:
            sanitized.append(
                tc.model_copy(
                    update={"error": _sanitize_tool_call_error(tc.tool_name)}
                )
            )
    return sanitized


@router.post(
    "/{session_id}/agent/ask",
    response_model=AgentAskResponse,
)
async def ask_circuit_agent(
    session_id: str,
    body: AgentAskRequest,
    agent: CircuitDiagnosisAgent = Depends(get_circuit_agent),
    user: AuthenticatedUser = Depends(get_current_user),
) -> AgentAskResponse:
    """Ask the controlled CircuitDiagnosisAgent a question about an authorized session."""
    owner_id = user.sub
    try:
        result = await run_in_threadpool(
            agent.answer_question,
            session_id=session_id,
            question=body.question,
            owner_id=owner_id,
        )
        return AgentAskResponse(
            session_id=session_id,
            answer=result.answer,
            citations=result.citations,
            tool_calls=_sanitize_tool_calls(result.tool_calls),
            round_trips=result.round_trips,
            needs_clarification=result.needs_clarification,
            fallback_used=result.fallback_used,
            unavailable_reason=result.unavailable_reason,
        )
    except Exception as exc:
        raise _map_domain_error(exc) from exc
