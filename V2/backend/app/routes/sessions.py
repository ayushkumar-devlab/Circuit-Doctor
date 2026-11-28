from typing import Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile, status
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse

from app.core.config import Settings
from app.models.api import (
    ConfirmSessionRequest,
    ConfirmSessionResponse,
    CreateSessionResponse,
    ErrorResponse,
    ObservationRequest,
    ObservationResponse,
    SessionDetailResponse,
    SessionReportResponse,
)
from app.services.ai_usage import (
    AIProviderUnavailableError,
    AIQuotaExceededError,
    AIRateLimitError,
    AIUsageStoreUnavailableError,
)
from app.services.diagnostic_service import DiagnosticValidationError
from app.services.gemini_service import (
    GeminiConfigurationError,
    GeminiServiceError,
    GeminiTimeoutError,
)
from app.services.image_service import ImageValidationError
from app.services.session_service import (
    BadRequestError,
    ConflictError,
    RecoverablePerceptionError,
    SessionService,
)
from app.services.session_store import (
    SessionConflictError,
    SessionExpiredError,
    SessionNotFoundError,
    SessionStoreUnavailableError,
)
from app.services.state_machine import StateTransitionError

router = APIRouter(prefix="/api/sessions", tags=["sessions"])


def get_settings_dep(request: Request) -> Settings:
    return request.app.state.settings


def get_session_service(request: Request) -> SessionService:
    return request.app.state.session_service


async def _read_upload_bounded(upload: UploadFile, max_bytes: int) -> bytes:
    """Read uploaded file in chunks and abort before buffering oversized files."""
    chunks: list[bytes] = []
    total = 0
    chunk_size = 64 * 1024
    while True:
        chunk = await upload.read(chunk_size)
        if not chunk:
            break
        total += len(chunk)
        if total > max_bytes:
            raise HTTPException(
                status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                detail=f"Uploaded image exceeds maximum allowed size ({max_bytes} bytes).",
            )
        chunks.append(chunk)
    return b"".join(chunks)


def _map_domain_error(exc: Exception) -> HTTPException:
    if isinstance(exc, (BadRequestError, ImageValidationError)):
        return HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    if isinstance(exc, SessionNotFoundError):
        return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found.")
    if isinstance(exc, SessionExpiredError):
        return HTTPException(status_code=status.HTTP_410_GONE, detail="Session has expired.")
    if isinstance(exc, (ConflictError, SessionConflictError, StateTransitionError)):
        return HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    if isinstance(exc, (AIQuotaExceededError, AIRateLimitError)):
        return HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=str(exc),
        )
    if isinstance(exc, AIProviderUnavailableError):
        return HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        )
    if isinstance(exc, AIUsageStoreUnavailableError):
        return HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Daily AI usage store is currently unavailable.",
        )
    if isinstance(exc, GeminiConfigurationError):
        return HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="AI service is not configured.",
        )
    if isinstance(exc, GeminiTimeoutError):
        return HTTPException(
            status_code=status.HTTP_504_GATEWAY_TIMEOUT,
            detail="AI service timed out. Please try again.",
        )
    if isinstance(exc, (GeminiServiceError, DiagnosticValidationError)):
        return HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=str(exc),
        )
    if isinstance(exc, SessionStoreUnavailableError):
        return HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Session store is currently unavailable.",
        )
    return HTTPException(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        detail="An unexpected error occurred.",
    )


@router.post(
    "",
    response_model=CreateSessionResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_session(
    image: UploadFile = File(...),
    problem: str = Form(...),
    specs: Optional[str] = Form(default=None),
    settings: Settings = Depends(get_settings_dep),
    service: SessionService = Depends(get_session_service),
) -> CreateSessionResponse | JSONResponse:
    raw_bytes = await _read_upload_bounded(image, settings.max_image_bytes)
    try:
        return await run_in_threadpool(
            service.create_session,
            raw_image_bytes=raw_bytes,
            problem=problem,
            specs_raw=specs,
        )
    except RecoverablePerceptionError as exc:
        http_exc = _map_domain_error(exc.cause)
        return JSONResponse(
            status_code=http_exc.status_code,
            content=ErrorResponse(
                error=f"HTTP_{http_exc.status_code}",
                detail=str(http_exc.detail),
                session_id=exc.session_id,
            ).model_dump(),
        )
    except Exception as exc:
        raise _map_domain_error(exc) from exc


@router.post(
    "/{session_id}/retry-perception",
    response_model=CreateSessionResponse,
)
async def retry_perception(
    session_id: str,
    image: UploadFile = File(...),
    settings: Settings = Depends(get_settings_dep),
    service: SessionService = Depends(get_session_service),
) -> CreateSessionResponse | JSONResponse:
    raw_bytes = await _read_upload_bounded(image, settings.max_image_bytes)
    try:
        return await run_in_threadpool(
            service.retry_perception,
            session_id=session_id,
            raw_image_bytes=raw_bytes,
        )
    except RecoverablePerceptionError as exc:
        http_exc = _map_domain_error(exc.cause)
        return JSONResponse(
            status_code=http_exc.status_code,
            content=ErrorResponse(
                error=f"HTTP_{http_exc.status_code}",
                detail=str(http_exc.detail),
                session_id=exc.session_id,
            ).model_dump(),
        )
    except Exception as exc:
        raise _map_domain_error(exc) from exc


@router.post(
    "/{session_id}/confirm",
    response_model=ConfirmSessionResponse,
)
def confirm_session(
    session_id: str,
    body: ConfirmSessionRequest,
    service: SessionService = Depends(get_session_service),
) -> ConfirmSessionResponse:
    try:
        return service.confirm_session(
            session_id=session_id,
            client_circuit_model=body.circuit_model,
        )
    except Exception as exc:
        raise _map_domain_error(exc) from exc


@router.post(
    "/{session_id}/observations",
    response_model=ObservationResponse,
)
def submit_observation(
    session_id: str,
    body: ObservationRequest,
    service: SessionService = Depends(get_session_service),
) -> ObservationResponse:
    try:
        return service.submit_observation(session_id=session_id, req=body)
    except Exception as exc:
        raise _map_domain_error(exc) from exc


@router.get(
    "/{session_id}",
    response_model=SessionDetailResponse,
)
def get_session(
    session_id: str,
    service: SessionService = Depends(get_session_service),
) -> SessionDetailResponse:
    try:
        return service.get_session(session_id)
    except Exception as exc:
        raise _map_domain_error(exc) from exc


@router.get(
    "/{session_id}/report",
    response_model=SessionReportResponse,
)
def get_session_report(
    session_id: str,
    service: SessionService = Depends(get_session_service),
) -> SessionReportResponse:
    try:
        return service.get_report(session_id)
    except Exception as exc:
        raise _map_domain_error(exc) from exc
