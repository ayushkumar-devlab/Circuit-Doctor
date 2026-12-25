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
    ManualCircuitRequest,
    ObservationRequest,
    ObservationResponse,
    SessionDetailResponse,
    SessionReportResponse,
)
from app.services.ai_usage import (
    AIProviderUnavailableError,
    AIQuotaExceededError,
    AIRateLimitError,
    AIUsageIdentityError,
    AIUsageStoreUnavailableError,
)
from app.services.diagnostic_service import DiagnosticValidationError
from app.services.gemini_service import (
    GeminiConfigurationError,
    GeminiServiceError,
    GeminiTimeoutError,
)
from app.services.iap_auth import (
    AuthenticatedUser,
    IAPConfigurationError,
    IAPUnauthorizedError,
)
from app.services.image_service import ImageValidationError
from app.services.rate_limit import (
    RateLimiter,
    RateLimitIdentityError,
    RateLimitExceededError,
    RateLimitStoreUnavailableError,
)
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


def get_rate_limiter(request: Request) -> RateLimiter:
    return request.app.state.rate_limiter


def get_current_user(request: Request) -> AuthenticatedUser:
    iap_auth = request.app.state.iap_authenticator
    if iap_auth.required:
        try:
            user = iap_auth.authenticate_headers(request.headers)
            if user is None:
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="Missing IAP authentication assertion.",
                )
            return user
        except IAPUnauthorizedError as exc:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail=str(exc),
            ) from exc
        except IAPConfigurationError as exc:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Authentication service is misconfigured or unavailable.",
            ) from exc

    guest_id, new_token = request.app.state.guest_authenticator.resolve_or_issue_guest(
        request.cookies
    )
    if new_token is not None:
        request.state.pending_guest_cookie = new_token
    return AuthenticatedUser(sub=guest_id)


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
    if isinstance(exc, (AIUsageIdentityError, RateLimitIdentityError)):
        return HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Verified identity is required.",
        )
    if isinstance(exc, (BadRequestError, ImageValidationError)):
        return HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    if isinstance(exc, SessionNotFoundError):
        return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found.")
    if isinstance(exc, SessionExpiredError):
        return HTTPException(status_code=status.HTTP_410_GONE, detail="Session has expired.")
    if isinstance(exc, (ConflictError, SessionConflictError, StateTransitionError)):
        return HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    if isinstance(exc, (AIQuotaExceededError, AIRateLimitError, RateLimitExceededError)):
        return HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=str(exc),
        )
    if isinstance(exc, RateLimitStoreUnavailableError):
        return HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Rate limit service is currently unavailable.",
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
            detail="AI service returned an unusable response. Please retry.",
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
    "/demo",
    response_model=SessionDetailResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_demo_session(
    service: SessionService = Depends(get_session_service),
    user: AuthenticatedUser = Depends(get_current_user),
) -> SessionDetailResponse:
    """Create a deterministic NE555 astable demo session bound to the current owner (zero AI calls/quota)."""
    try:
        return service.create_demo_session(owner_id=user.sub)
    except Exception as exc:
        raise _map_domain_error(exc) from exc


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
    rate_limiter: RateLimiter = Depends(get_rate_limiter),
    user: AuthenticatedUser = Depends(get_current_user),
) -> CreateSessionResponse | JSONResponse:
    owner_id = user.sub
    try:
        await run_in_threadpool(
            rate_limiter.check_and_consume,
            user_id=owner_id,
            action="create_session",
        )
    except Exception as exc:
        raise _map_domain_error(exc) from exc

    raw_bytes = await _read_upload_bounded(image, settings.max_image_bytes)
    try:
        return await run_in_threadpool(
            service.create_session,
            raw_image_bytes=raw_bytes,
            problem=problem,
            specs_raw=specs,
            owner_id=owner_id,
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
    rate_limiter: RateLimiter = Depends(get_rate_limiter),
    user: AuthenticatedUser = Depends(get_current_user),
) -> CreateSessionResponse | JSONResponse:
    owner_id = user.sub
    try:
        await run_in_threadpool(
            rate_limiter.check_and_consume,
            user_id=owner_id,
            action="retry_perception",
        )
    except Exception as exc:
        raise _map_domain_error(exc) from exc

    raw_bytes = await _read_upload_bounded(image, settings.max_image_bytes)
    try:
        return await run_in_threadpool(
            service.retry_perception,
            session_id=session_id,
            raw_image_bytes=raw_bytes,
            owner_id=owner_id,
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
    "/{session_id}/manual-circuit",
    response_model=CreateSessionResponse,
)
def submit_manual_circuit(
    session_id: str,
    body: ManualCircuitRequest,
    service: SessionService = Depends(get_session_service),
    rate_limiter: RateLimiter = Depends(get_rate_limiter),
    user: AuthenticatedUser = Depends(get_current_user),
) -> CreateSessionResponse:
    owner_id = user.sub
    try:
        rate_limiter.check_and_consume(user_id=owner_id, action="manual_circuit")
        return service.submit_manual_circuit(
            session_id=session_id,
            circuit_model=body.circuit_model,
            owner_id=owner_id,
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
    rate_limiter: RateLimiter = Depends(get_rate_limiter),
    user: AuthenticatedUser = Depends(get_current_user),
) -> ConfirmSessionResponse:
    owner_id = user.sub
    try:
        rate_limiter.check_and_consume(user_id=owner_id, action="confirm_session")
        return service.confirm_session(
            session_id=session_id,
            client_circuit_model=body.circuit_model,
            manual_only=body.manual_only,
            owner_id=owner_id,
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
    rate_limiter: RateLimiter = Depends(get_rate_limiter),
    user: AuthenticatedUser = Depends(get_current_user),
) -> ObservationResponse:
    owner_id = user.sub
    try:
        rate_limiter.check_and_consume(user_id=owner_id, action="submit_observation")
        return service.submit_observation(
            session_id=session_id, req=body, owner_id=owner_id
        )
    except Exception as exc:
        raise _map_domain_error(exc) from exc


@router.get(
    "/{session_id}",
    response_model=SessionDetailResponse,
)
def get_session(
    session_id: str,
    service: SessionService = Depends(get_session_service),
    user: AuthenticatedUser = Depends(get_current_user),
) -> SessionDetailResponse:
    owner_id = user.sub
    try:
        return service.get_session(session_id, owner_id=owner_id)
    except Exception as exc:
        raise _map_domain_error(exc) from exc


@router.get(
    "/{session_id}/report",
    response_model=SessionReportResponse,
)
def get_session_report(
    session_id: str,
    service: SessionService = Depends(get_session_service),
    user: AuthenticatedUser = Depends(get_current_user),
) -> SessionReportResponse:
    owner_id = user.sub
    try:
        return service.get_report(session_id, owner_id=owner_id)
    except Exception as exc:
        raise _map_domain_error(exc) from exc
