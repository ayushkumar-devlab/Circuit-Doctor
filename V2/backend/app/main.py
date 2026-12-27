from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Optional

from fastapi import FastAPI, HTTPException, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse

from app.core.config import (
    SUPPORTED_AI_PROVIDERS,
    Settings,
    get_settings,
    is_production_environment,
)
from app.models.api import ErrorResponse, HealthResponse
from app.routes.agent import router as agent_router
from app.routes.sessions import router as sessions_router
from app.services.ai_usage import (
    FirestoreDailyUsageTracker,
    PostgresDailyUsageTracker,
    UsageTracker,
    create_usage_tracker,
)
from app.services.circuit_agent import CircuitDiagnosisAgent
from app.services.diagnostic_service import DiagnosticService
from app.services.gemini_service import GeminiService
from app.services.groq_service import GroqService
from app.services.guest_auth import GuestAuthenticator
from app.services.iap_auth import IAPAuthenticator
from app.services.knowledge_store import PostgresKnowledgeStore, create_knowledge_store
from app.services.rag_service import RAGService
from app.services.rate_limit import (
    FirestoreRateLimiter,
    PostgresRateLimiter,
    RateLimiter,
    create_rate_limiter,
)
from app.services.session_service import SessionService
from app.services.session_store import (
    FirestoreSessionStore,
    PostgresSessionStore,
    SessionStore,
    create_session_store,
)


def create_app(
    *,
    settings: Optional[Settings] = None,
    store: Optional[SessionStore] = None,
    gemini_service: Optional[Any] = None,
    diagnostic_service: Optional[DiagnosticService] = None,
    iap_authenticator: Optional[IAPAuthenticator] = None,
    guest_authenticator: Optional[GuestAuthenticator] = None,
    rate_limiter: Optional[RateLimiter] = None,
    usage_tracker: Optional[UsageTracker] = None,
    rag_service: Optional[RAGService] = None,
    circuit_agent: Optional[CircuitDiagnosisAgent] = None,
) -> FastAPI:
    """Create and configure the Circuit Doc FastAPI application."""
    cfg = settings or get_settings()
    production = is_production_environment(cfg.app_environment)
    if cfg.ai_provider not in SUPPORTED_AI_PROVIDERS:
        raise ValueError(
            f"Unsupported AI_PROVIDER '{cfg.ai_provider}'. "
            f"Expected one of: {', '.join(SUPPORTED_AI_PROVIDERS)}."
        )
    if cfg.iap_auth_required:
        if cfg.session_store != "firestore":
            raise ValueError(
                "IAP_AUTH_REQUIRED=true requires SESSION_STORE='firestore'."
            )
        if not cfg.rate_limit_enabled:
            raise ValueError(
                "IAP_AUTH_REQUIRED=true requires RATE_LIMIT_ENABLED=true."
            )
    if production and cfg.session_store not in ("firestore", "postgres"):
        raise ValueError("Production requires SESSION_STORE='firestore' or 'postgres'.")
    if production and not cfg.rate_limit_enabled:
        raise ValueError("Production requires RATE_LIMIT_ENABLED=true.")
    elif cfg.session_store in ("firestore", "postgres") and not cfg.rate_limit_enabled:
        raise ValueError(
            f"SESSION_STORE='{cfg.session_store}' in public mode requires RATE_LIMIT_ENABLED=true."
        )
    resolved_guest_auth = guest_authenticator or GuestAuthenticator(cfg)
    resolved_store = store or create_session_store(cfg)
    resolved_usage_tracker = usage_tracker or create_usage_tracker(cfg, store=resolved_store)
    resolved_rate_limiter = rate_limiter or create_rate_limiter(cfg, store=resolved_store)
    if production:
        if cfg.session_store == "firestore":
            if not isinstance(resolved_store, FirestoreSessionStore):
                raise ValueError("Production requires a Firestore-backed session store.")
            if not isinstance(resolved_usage_tracker, FirestoreDailyUsageTracker):
                raise ValueError("Production requires a Firestore-backed daily AI quota store.")
            if not isinstance(resolved_rate_limiter, FirestoreRateLimiter):
                raise ValueError("Production requires a Firestore-backed rate-limit store.")
        elif cfg.session_store == "postgres":
            if not isinstance(resolved_store, PostgresSessionStore):
                raise ValueError("Production requires a PostgreSQL-backed session store.")
            if not isinstance(resolved_usage_tracker, PostgresDailyUsageTracker):
                raise ValueError("Production requires a PostgreSQL-backed daily AI quota store.")
            if not isinstance(resolved_rate_limiter, PostgresRateLimiter):
                raise ValueError("Production requires a PostgreSQL-backed rate-limit store.")
    if gemini_service is not None:
        resolved_perception = gemini_service
    elif cfg.ai_provider == "groq":
        resolved_perception = GroqService(settings=cfg, usage_tracker=resolved_usage_tracker)
    else:
        resolved_perception = GeminiService(settings=cfg, usage_tracker=resolved_usage_tracker)
    resolved_diag = diagnostic_service or DiagnosticService(
        settings=cfg, usage_tracker=resolved_usage_tracker
    )
    resolved_rag = rag_service or RAGService(
        settings=cfg,
        store=create_knowledge_store(cfg, store=resolved_store),
        usage_tracker=resolved_usage_tracker,
    )
    if production and cfg.session_store == "postgres":
        if not isinstance(getattr(resolved_rag, "store", None), PostgresKnowledgeStore):
            raise ValueError("Production requires a PostgreSQL-backed knowledge store.")
    resolved_agent = circuit_agent or CircuitDiagnosisAgent(
        settings=cfg,
        session_store=resolved_store,
        rag_service=resolved_rag,
        usage_tracker=resolved_usage_tracker,
        rate_limiter=resolved_rate_limiter,
    )

    @asynccontextmanager
    async def lifespan(app_instance: FastAPI):
        if production:
            app_instance.state.knowledge_init_status = (
                resolved_rag.ensure_ne555_reference_pack_initialized()
            )
        yield

    app = FastAPI(
        title="Circuit Doc API",
        version="2.0.0",
        docs_url="/docs" if cfg.enable_api_docs else None,
        redoc_url="/redoc" if cfg.enable_api_docs else None,
        openapi_url="/openapi.json" if cfg.enable_api_docs else None,
        lifespan=lifespan,
    )

    app.state.settings = cfg
    app.state.session_store = resolved_store
    app.state.usage_tracker = resolved_usage_tracker
    app.state.iap_authenticator = iap_authenticator or IAPAuthenticator(cfg)
    app.state.guest_authenticator = resolved_guest_auth
    app.state.rate_limiter = resolved_rate_limiter
    app.state.rag_service = resolved_rag
    app.state.knowledge_init_status = resolved_rag.get_readiness_status()
    app.state.circuit_agent = resolved_agent
    app.state.session_service = SessionService(
        settings=cfg,
        store=resolved_store,
        gemini_service=resolved_perception,
        diagnostic_service=resolved_diag,
        usage_tracker=resolved_usage_tracker,
    )

    allowed_origins = [o for o in cfg.cors_origins if o and o != "*"]
    app.add_middleware(
        CORSMiddleware,
        allow_origins=allowed_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["Content-Type"],
    )

    @app.middleware("http")
    async def add_security_headers(request: Request, call_next):
        response = await call_next(request)
        pending_cookie = getattr(request.state, "pending_guest_cookie", None)
        if pending_cookie:
            ga = request.app.state.guest_authenticator
            response.set_cookie(
                key=ga.cookie_name,
                value=pending_cookie,
                max_age=ga.ttl_seconds,
                httponly=True,
                secure=ga.cookie_secure,
                samesite="lax",
                path="/",
            )
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.exception_handler(HTTPException)
    async def http_exception_handler(request: Request, exc: HTTPException):
        return JSONResponse(
            status_code=exc.status_code,
            content=ErrorResponse(
                error=f"HTTP_{exc.status_code}",
                detail=str(exc.detail),
            ).model_dump(),
        )

    @app.exception_handler(RequestValidationError)
    async def request_validation_exception_handler(
        request: Request,
        exc: RequestValidationError,
    ):
        return JSONResponse(
            status_code=422,
            content=ErrorResponse(
                error="HTTP_422",
                detail="Request validation failed. Check required fields and field values.",
            ).model_dump(),
        )

    @app.exception_handler(Exception)
    async def unhandled_exception_handler(request: Request, exc: Exception):
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content=ErrorResponse(
                error="INTERNAL_SERVER_ERROR",
                detail="An unexpected internal error occurred.",
            ).model_dump(),
        )

    @app.get("/health", response_model=HealthResponse, tags=["health"])
    async def health() -> HealthResponse:
        return HealthResponse(
            status="ok",
            service="Circuit Doc API",
            session_store=cfg.session_store,
        )

    app.include_router(sessions_router)
    app.include_router(agent_router)

    if cfg.static_dir:
        static_root = Path(cfg.static_dir).resolve()
        index_file = static_root / "index.html"
        if static_root.is_dir() and index_file.is_file():
            static_asset_exts = {
                ".js", ".css", ".png", ".jpg", ".jpeg", ".webp",
                ".svg", ".ico", ".map", ".json", ".woff", ".woff2", ".txt",
            }

            @app.get("/{full_path:path}", include_in_schema=False)
            async def serve_spa(full_path: str):
                clean = full_path.lstrip("/")
                if (
                    clean == "api"
                    or clean.startswith("api/")
                    or clean in ("health", "docs", "redoc", "openapi.json")
                ):
                    raise HTTPException(status_code=404, detail="Not found")

                if clean:
                    candidate = (static_root / clean).resolve()
                    if candidate.is_relative_to(static_root) and candidate.is_file():
                        return FileResponse(candidate)
                    if clean.startswith("assets/") or Path(clean).suffix.lower() in static_asset_exts:
                        raise HTTPException(status_code=404, detail="Asset not found")

                return FileResponse(index_file)

    return app


app = create_app()
