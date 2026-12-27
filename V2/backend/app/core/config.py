import os
from dataclasses import dataclass
from pathlib import Path
from typing import Optional


def _parse_bool(value: Optional[str], default: bool) -> bool:
    if value is None:
        return default
    return value.strip().lower() in ("1", "true", "yes", "on")


def _parse_csv(value: Optional[str], default: tuple[str, ...]) -> tuple[str, ...]:
    if not value or not value.strip():
        return default
    return tuple(item.strip() for item in value.split(",") if item.strip())


DEFAULT_AI_PROVIDER = "gemini"
SUPPORTED_AI_PROVIDERS = ("gemini", "groq")
DEFAULT_GEMINI_MODEL = "gemini-3.8-flash"
DEFAULT_GROQ_MODEL = "qwen/qwen3.8-27b"
LOCAL_ENVIRONMENTS = frozenset({"", "local", "development", "dev", "test", "testing"})


def is_production_environment(environment: Optional[str]) -> bool:
    """Treat only explicitly local/test environment names as non-production."""
    return (environment or "local").strip().lower() not in LOCAL_ENVIRONMENTS


@dataclass(frozen=True)
class Settings:
    """Application configuration loaded from environment variables."""

    ai_provider: str = DEFAULT_AI_PROVIDER
    gemini_api_key: Optional[str] = None
    gemini_model_id: str = DEFAULT_GEMINI_MODEL
    gemini_max_output_tokens: int = 2048
    gemini_timeout_seconds: float = 30.0
    gemini_embedding_model: str = "gemini-embedding-001"
    gemini_embedding_dimensions: int = 3072
    rag_knowledge_db_path: str = str(
        Path(__file__).resolve().parent.parent.parent / "data" / "circuit_doc_knowledge.db"
    )
    groq_api_key: Optional[str] = None
    groq_model_id: str = DEFAULT_GROQ_MODEL
    max_ai_requests_per_session: int = 5
    max_followup_ai_requests_per_session: int = 3
    max_daily_ai_requests: int = 30
    max_user_daily_ai_requests: int = 10
    max_ai_retries: int = 1
    max_retry_delay_seconds: float = 2.0
    max_image_bytes: int = 10 * 1024 * 1024
    max_image_pixels: int = 4_000_000
    max_image_dimension: int = 4096
    session_store: str = "sqlite"
    database_url: Optional[str] = None
    database_connect_timeout_seconds: int = 15
    sqlite_db_path: str = str(
        Path(__file__).resolve().parent.parent.parent / "data" / "circuit_doc_sessions.db"
    )
    firestore_collection: str = "circuit_doc_sessions"
    ai_usage_collection: str = "ai_usage_daily"
    ai_rate_limit_collection: str = "ai_rate_limits"
    session_ttl_seconds: int = 86400
    iap_auth_required: bool = False
    iap_jwt_audience: Optional[str] = None
    iap_certs_url: str = "https://www.gstatic.com/iap/verify/public_key"
    iap_certs_cache_ttl_seconds: int = 3600
    app_environment: str = "local"
    guest_cookie_secret: Optional[str] = None
    guest_cookie_name: str = "circuit_doc_guest"
    guest_cookie_ttl_seconds: int = 604800
    guest_cookie_secure: bool = False
    rate_limit_enabled: bool = True
    rate_limit_window_seconds: int = 60
    rate_limit_max_requests: int = 10
    cors_origins: tuple[str, ...] = ("http://localhost:5173", "http://127.0.0.1:5173")
    enable_api_docs: bool = True
    max_problem_length: int = 2000
    max_specs_bytes: int = 16384
    max_session_doc_bytes: int = 900000
    static_dir: Optional[str] = None


def get_settings() -> Settings:
    """Load configuration from environment without hardcoding API keys or model IDs."""
    return Settings(
        ai_provider=os.getenv("AI_PROVIDER", DEFAULT_AI_PROVIDER).strip().lower(),
        gemini_api_key=os.getenv("GEMINI_API_KEY") or None,
        gemini_model_id=(
            os.getenv("GEMINI_MODEL_ID")
            or os.getenv("GEMINI_MODEL")
            or DEFAULT_GEMINI_MODEL
        ),
        gemini_max_output_tokens=int(
            os.getenv("MAX_AI_OUTPUT_TOKENS")
            or os.getenv("GEMINI_MAX_OUTPUT_TOKENS")
            or "2048"
        ),
        gemini_timeout_seconds=float(os.getenv("GEMINI_TIMEOUT_SECONDS", "30.0")),
        gemini_embedding_model=(
            os.getenv("GEMINI_EMBEDDING_MODEL") or "gemini-embedding-001"
        ),
        gemini_embedding_dimensions=max(
            1, int(os.getenv("GEMINI_EMBEDDING_DIMENSIONS", "3072"))
        ),
        rag_knowledge_db_path=os.getenv(
            "RAG_KNOWLEDGE_DB_PATH",
            str(
                Path(__file__).resolve().parent.parent.parent
                / "data"
                / "circuit_doc_knowledge.db"
            ),
        ),
        groq_api_key=os.getenv("GROQ_API_KEY") or None,
        groq_model_id=os.getenv("GROQ_MODEL_ID") or DEFAULT_GROQ_MODEL,
        max_ai_requests_per_session=int(os.getenv("MAX_AI_REQUESTS_PER_SESSION", "5")),
        max_followup_ai_requests_per_session=int(
            os.getenv("MAX_FOLLOWUP_AI_REQUESTS_PER_SESSION", "3")
        ),
        max_daily_ai_requests=int(os.getenv("MAX_DAILY_AI_REQUESTS", "30")),
        max_user_daily_ai_requests=int(os.getenv("MAX_USER_DAILY_AI_REQUESTS", "10")),
        max_ai_retries=int(os.getenv("MAX_AI_RETRIES", "1")),
        max_retry_delay_seconds=float(os.getenv("MAX_RETRY_DELAY_SECONDS", "2.0")),
        max_image_bytes=int(os.getenv("MAX_IMAGE_BYTES", str(10 * 1024 * 1024))),
        max_image_pixels=int(os.getenv("MAX_IMAGE_PIXELS", "4000000")),
        max_image_dimension=int(os.getenv("MAX_IMAGE_DIMENSION", "4096")),
        session_store=os.getenv("SESSION_STORE", "sqlite").strip().lower(),
        database_url=(os.getenv("DATABASE_URL") or "").strip() or None,
        database_connect_timeout_seconds=max(
            1, int(os.getenv("DATABASE_CONNECT_TIMEOUT_SECONDS", "15"))
        ),
        sqlite_db_path=os.getenv(
            "SQLITE_DB_PATH",
            str(
                Path(__file__).resolve().parent.parent.parent
                / "data"
                / "circuit_doc_sessions.db"
            ),
        ),
        firestore_collection=os.getenv("FIRESTORE_COLLECTION", "circuit_doc_sessions"),
        ai_usage_collection=os.getenv("AI_USAGE_COLLECTION", "ai_usage_daily"),
        ai_rate_limit_collection=os.getenv("AI_RATE_LIMIT_COLLECTION", "ai_rate_limits"),
        session_ttl_seconds=int(os.getenv("SESSION_TTL_SECONDS", "86400")),
        iap_auth_required=_parse_bool(os.getenv("IAP_AUTH_REQUIRED"), False),
        iap_jwt_audience=os.getenv("IAP_JWT_AUDIENCE") or None,
        iap_certs_url=os.getenv(
            "IAP_CERTS_URL", "https://www.gstatic.com/iap/verify/public_key"
        ),
        iap_certs_cache_ttl_seconds=int(
            os.getenv("IAP_CERTS_CACHE_TTL_SECONDS", "3600")
        ),
        app_environment=os.getenv("APP_ENVIRONMENT", "local").strip().lower(),
        guest_cookie_secret=os.getenv("GUEST_COOKIE_SECRET") or None,
        guest_cookie_name=os.getenv("GUEST_COOKIE_NAME", "circuit_doc_guest").strip()
        or "circuit_doc_guest",
        guest_cookie_ttl_seconds=int(
            os.getenv("GUEST_COOKIE_TTL_SECONDS", "604800")
        ),
        guest_cookie_secure=_parse_bool(os.getenv("GUEST_COOKIE_SECURE"), False),
        rate_limit_enabled=_parse_bool(os.getenv("RATE_LIMIT_ENABLED"), True),
        rate_limit_window_seconds=int(os.getenv("RATE_LIMIT_WINDOW_SECONDS", "60")),
        rate_limit_max_requests=int(os.getenv("RATE_LIMIT_MAX_REQUESTS", "10")),
        cors_origins=_parse_csv(
            os.getenv("CORS_ORIGINS"),
            ("http://localhost:5173", "http://127.0.0.1:5173"),
        ),
        enable_api_docs=_parse_bool(os.getenv("ENABLE_API_DOCS"), True),
        max_problem_length=int(os.getenv("MAX_PROBLEM_LENGTH", "2000")),
        max_specs_bytes=int(os.getenv("MAX_SPECS_BYTES", "16384")),
        max_session_doc_bytes=int(os.getenv("MAX_SESSION_DOC_BYTES", "900000")),
        static_dir=os.getenv("STATIC_DIR") or None,
    )
