import contextlib
import contextvars
import hashlib
import logging
import math
import random
import re
import threading
import time
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Any, Callable, Optional

from app.services.gemini_service import GeminiServiceError
from app.services.postgres import PostgresConfigurationError, PostgresDatabase

logger = logging.getLogger(__name__)

_current_user_id_var: contextvars.ContextVar[Optional[str]] = contextvars.ContextVar(
    "circuit_doc_current_user_id", default=None
)


@contextlib.contextmanager
def scoped_usage_user(user_id: Optional[str]) -> Iterator[None]:
    """Bind authenticated user identity for nested AI quota reservations."""
    token = _current_user_id_var.set(user_id)
    try:
        yield
    finally:
        _current_user_id_var.reset(token)


def _user_quota_doc_suffix(user_id: str) -> str:
    return hashlib.sha256(user_id.encode("utf-8")).hexdigest()[:32]


class AIQuotaExceededError(GeminiServiceError):
    """Raised when application-level session or daily AI request budget is exhausted."""


class AIRateLimitError(GeminiServiceError):
    """Raised when the upstream AI provider returns HTTP 429 / rate limit."""


class AIProviderUnavailableError(GeminiServiceError):
    """Raised when the upstream AI provider returns HTTP 503 / service unavailable."""


class AIUsageStoreUnavailableError(RuntimeError):
    """Raised when the persistent daily AI usage store cannot be reached or fails."""


class AIUsageIdentityError(RuntimeError):
    """Raised when a daily AI quota reservation has no verified identity."""


def _effective_usage_user(user_id: Optional[str]) -> str:
    effective_user = user_id if user_id is not None else _current_user_id_var.get()
    clean_user = (effective_user or "").strip()
    if not clean_user:
        raise AIUsageIdentityError("A verified identity is required for daily AI quotas.")
    return clean_user


@dataclass(frozen=True)
class AIUsageRecord:
    """Safe usage metadata record (never contains API keys, images, or student PII)."""

    provider: str
    model_id: str
    request_count: int
    input_tokens: Optional[int]
    output_tokens: Optional[int]
    http_status: int
    rate_limited: bool
    timestamp: datetime = field(default_factory=lambda: datetime.now(timezone.utc))


class AIUsageTracker:
    """Thread-safe in-memory daily AI request budget (local single-process dev only; resets on restart)."""

    def __init__(
        self,
        max_daily_requests: int = 30,
        max_user_daily_requests: int = 10,
        now_fn: Optional[Callable[[], datetime]] = None,
    ) -> None:
        self._max_daily_requests = max(1, max_daily_requests)
        self._max_user_daily_requests = max(1, max_user_daily_requests)
        self._now_fn = now_fn or (lambda: datetime.now(timezone.utc))
        self._lock = threading.Lock()
        self._current_day: date = self._now_fn().date()
        self._daily_count: int = 0
        self._user_daily_counts: dict[str, int] = {}
        self._records: list[AIUsageRecord] = []

    def _rollover_if_needed(self) -> None:
        today = self._now_fn().date()
        if today != self._current_day:
            self._current_day = today
            self._daily_count = 0
            self._user_daily_counts.clear()

    def reserve_daily_slot(self, user_id: Optional[str] = None) -> int:
        """Reserve one request from the per-user and global daily budgets or fail clearly."""
        effective_user = _effective_usage_user(user_id)
        with self._lock:
            self._rollover_if_needed()
            user_count = self._user_daily_counts.get(effective_user, 0)
            if user_count >= self._max_user_daily_requests:
                raise AIQuotaExceededError(
                    f"Per-user daily AI request budget ({self._max_user_daily_requests}) exhausted. "
                    "Free-tier safety cap prevents further AI calls today."
                )
            if self._daily_count >= self._max_daily_requests:
                raise AIQuotaExceededError(
                    f"Daily application AI request budget ({self._max_daily_requests}) exhausted. "
                    "Free-tier safety cap prevents further AI calls today."
                )
            self._user_daily_counts[effective_user] = user_count + 1
            self._daily_count += 1
            return self._daily_count

    def record_usage(
        self,
        *,
        provider: str,
        model_id: str,
        http_status: int,
        rate_limited: bool = False,
        input_tokens: Optional[int] = None,
        output_tokens: Optional[int] = None,
    ) -> AIUsageRecord:
        with self._lock:
            self._rollover_if_needed()
            rec = AIUsageRecord(
                provider=provider,
                model_id=model_id,
                request_count=self._daily_count,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                http_status=http_status,
                rate_limited=rate_limited,
            )
            self._records.append(rec)
            # Keep bounded in-memory history
            if len(self._records) > 500:
                self._records = self._records[-500:]
        logger.info(
            "AI usage: provider=%s model=%s status=%s rate_limited=%s in_tok=%s out_tok=%s daily_count=%s",
            rec.provider,
            rec.model_id,
            rec.http_status,
            rec.rate_limited,
            rec.input_tokens,
            rec.output_tokens,
            rec.request_count,
        )
        return rec

    def get_records(self) -> list[AIUsageRecord]:
        with self._lock:
            return list(self._records)

    @property
    def daily_count(self) -> int:
        with self._lock:
            self._rollover_if_needed()
            return self._daily_count


class FirestoreDailyUsageTracker:
    """Atomic Firestore-backed daily AI request budget shared across workers and instances."""

    def __init__(
        self,
        *,
        collection_name: str = "ai_usage_daily",
        max_daily_requests: int = 30,
        max_user_daily_requests: int = 10,
        client: Optional[Any] = None,
        now_fn: Optional[Callable[[], datetime]] = None,
    ) -> None:
        self._collection_name = collection_name
        self._max_daily_requests = max(1, max_daily_requests)
        self._max_user_daily_requests = max(1, max_user_daily_requests)
        self._now_fn = now_fn or (lambda: datetime.now(timezone.utc))
        self._lock = threading.Lock()
        self._records: list[AIUsageRecord] = []
        self._last_count: int = 0

        if client is not None:
            self._client = client
        else:
            try:
                from google.cloud import firestore  # type: ignore

                self._client = firestore.Client()
            except Exception as exc:
                raise AIUsageStoreUnavailableError(
                    "Firestore daily AI usage store is configured but unavailable."
                ) from exc

    def reserve_daily_slot(self, user_id: Optional[str] = None) -> int:
        """Atomically reserve one global (and per-user) daily AI slot in Firestore."""
        effective_user = _effective_usage_user(user_id)
        now = self._now_fn()
        if now.tzinfo is None:
            now = now.replace(tzinfo=timezone.utc)
        day_key = now.astimezone(timezone.utc).date().isoformat()

        try:
            from google.cloud import firestore  # type: ignore

            global_ref = self._client.collection(self._collection_name).document(day_key)
            user_ref = self._client.collection(self._collection_name).document(
                f"{day_key}__user__{_user_quota_doc_suffix(effective_user)}"
            )
            transaction = self._client.transaction()

            @firestore.transactional
            def _reserve_in_tx(tx: Any) -> int:
                global_snap = global_ref.get(transaction=tx)
                global_current = (
                    int((global_snap.to_dict() or {}).get("count", 0))
                    if global_snap.exists
                    else 0
                )

                user_current = 0
                user_snap = user_ref.get(transaction=tx)
                user_current = (
                    int((user_snap.to_dict() or {}).get("count", 0))
                    if user_snap.exists
                    else 0
                )
                if user_current >= self._max_user_daily_requests:
                    raise AIQuotaExceededError(
                        f"Per-user daily AI request budget ({self._max_user_daily_requests}) exhausted. "
                        "Free-tier safety cap prevents further AI calls today."
                    )

                if global_current >= self._max_daily_requests:
                    raise AIQuotaExceededError(
                        f"Daily application AI request budget ({self._max_daily_requests}) exhausted. "
                        "Free-tier safety cap prevents further AI calls today."
                    )

                new_global = global_current + 1
                tx.set(
                    global_ref,
                    {
                        "count": new_global,
                        "updated_at": now,
                        "schema_version": 1,
                    },
                )
                tx.set(
                    user_ref,
                    {
                        "count": user_current + 1,
                        "updated_at": now,
                        "schema_version": 1,
                    },
                )
                return new_global

            reserved = _reserve_in_tx(transaction)
        except AIQuotaExceededError:
            raise
        except Exception as exc:
            raise AIUsageStoreUnavailableError(
                f"Failed to reserve daily AI quota in Firestore: {type(exc).__name__}"
            ) from exc

        with self._lock:
            self._last_count = reserved
        return reserved

    def record_usage(
        self,
        *,
        provider: str,
        model_id: str,
        http_status: int,
        rate_limited: bool = False,
        input_tokens: Optional[int] = None,
        output_tokens: Optional[int] = None,
    ) -> AIUsageRecord:
        with self._lock:
            rec = AIUsageRecord(
                provider=provider,
                model_id=model_id,
                request_count=self._last_count,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                http_status=http_status,
                rate_limited=rate_limited,
            )
            self._records.append(rec)
            if len(self._records) > 500:
                self._records = self._records[-500:]
        logger.info(
            "AI usage: provider=%s model=%s status=%s rate_limited=%s in_tok=%s out_tok=%s daily_count=%s",
            rec.provider,
            rec.model_id,
            rec.http_status,
            rec.rate_limited,
            rec.input_tokens,
            rec.output_tokens,
            rec.request_count,
        )
        return rec

    def get_records(self) -> list[AIUsageRecord]:
        with self._lock:
            return list(self._records)


class PostgresDailyUsageTracker:
    """Atomic PostgreSQL-backed daily AI request budget shared across workers and instances."""

    def __init__(
        self,
        *,
        database_url: Optional[str],
        max_daily_requests: int = 30,
        max_user_daily_requests: int = 10,
        connect_timeout: int = 15,
        db: Optional[PostgresDatabase] = None,
        now_fn: Optional[Callable[[], datetime]] = None,
    ) -> None:
        self._max_daily_requests = max(1, max_daily_requests)
        self._max_user_daily_requests = max(1, max_user_daily_requests)
        self._now_fn = now_fn or (lambda: datetime.now(timezone.utc))
        self._lock = threading.Lock()
        self._records: list[AIUsageRecord] = []
        self._last_count: int = 0
        self._db = db or PostgresDatabase(database_url, connect_timeout=connect_timeout)

        try:
            with self._db.transaction() as conn:
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS ai_usage_daily (
                        usage_key TEXT PRIMARY KEY,
                        usage_date DATE NOT NULL,
                        scope TEXT NOT NULL,
                        count INTEGER NOT NULL,
                        updated_at TIMESTAMPTZ NOT NULL
                    )
                    """
                )
        except PostgresConfigurationError:
            raise
        except Exception as exc:
            raise AIUsageStoreUnavailableError(
                f"PostgreSQL daily AI usage store is unavailable: {type(exc).__name__}"
            ) from exc

    def reserve_daily_slot(self, user_id: Optional[str] = None) -> int:
        """Atomically reserve one global and per-user daily AI slot in PostgreSQL."""
        effective_user = _effective_usage_user(user_id)
        now = self._now_fn()
        if now.tzinfo is None:
            now = now.replace(tzinfo=timezone.utc)
        utc_now = now.astimezone(timezone.utc)
        usage_date = utc_now.date()
        day_key = usage_date.isoformat()
        global_key = day_key
        user_key = f"{day_key}__user__{_user_quota_doc_suffix(effective_user)}"

        try:
            with self._db.transaction() as conn:
                conn.execute(
                    """
                    INSERT INTO ai_usage_daily (usage_key, usage_date, scope, count, updated_at)
                    VALUES (%s, %s, 'global', 0, %s)
                    ON CONFLICT (usage_key) DO NOTHING
                    """,
                    (global_key, usage_date, utc_now),
                )
                global_row = conn.execute(
                    "SELECT count FROM ai_usage_daily WHERE usage_key = %s FOR UPDATE",
                    (global_key,),
                ).fetchone()
                global_current = int(global_row[0]) if global_row is not None else 0

                conn.execute(
                    """
                    INSERT INTO ai_usage_daily (usage_key, usage_date, scope, count, updated_at)
                    VALUES (%s, %s, 'user', 0, %s)
                    ON CONFLICT (usage_key) DO NOTHING
                    """,
                    (user_key, usage_date, utc_now),
                )
                user_row = conn.execute(
                    "SELECT count FROM ai_usage_daily WHERE usage_key = %s FOR UPDATE",
                    (user_key,),
                ).fetchone()
                user_current = int(user_row[0]) if user_row is not None else 0

                if user_current >= self._max_user_daily_requests:
                    raise AIQuotaExceededError(
                        f"Per-user daily AI request budget ({self._max_user_daily_requests}) exhausted. "
                        "Free-tier safety cap prevents further AI calls today."
                    )
                if global_current >= self._max_daily_requests:
                    raise AIQuotaExceededError(
                        f"Daily application AI request budget ({self._max_daily_requests}) exhausted. "
                        "Free-tier safety cap prevents further AI calls today."
                    )

                new_global = global_current + 1
                new_user = user_current + 1
                conn.execute(
                    "UPDATE ai_usage_daily SET count = %s, updated_at = %s WHERE usage_key = %s",
                    (new_global, utc_now, global_key),
                )
                conn.execute(
                    "UPDATE ai_usage_daily SET count = %s, updated_at = %s WHERE usage_key = %s",
                    (new_user, utc_now, user_key),
                )
                reserved = new_global
        except AIQuotaExceededError:
            raise
        except Exception as exc:
            raise AIUsageStoreUnavailableError(
                f"Failed to reserve daily AI quota in PostgreSQL: {type(exc).__name__}"
            ) from exc

        with self._lock:
            self._last_count = reserved
        return reserved

    def record_usage(
        self,
        *,
        provider: str,
        model_id: str,
        http_status: int,
        rate_limited: bool = False,
        input_tokens: Optional[int] = None,
        output_tokens: Optional[int] = None,
    ) -> AIUsageRecord:
        with self._lock:
            rec = AIUsageRecord(
                provider=provider,
                model_id=model_id,
                request_count=self._last_count,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                http_status=http_status,
                rate_limited=rate_limited,
            )
            self._records.append(rec)
            if len(self._records) > 500:
                self._records = self._records[-500:]
        logger.info(
            "AI usage: provider=%s model=%s status=%s rate_limited=%s in_tok=%s out_tok=%s daily_count=%s",
            rec.provider,
            rec.model_id,
            rec.http_status,
            rec.rate_limited,
            rec.input_tokens,
            rec.output_tokens,
            rec.request_count,
        )
        return rec

    def get_records(self) -> list[AIUsageRecord]:
        with self._lock:
            return list(self._records)


UsageTracker = AIUsageTracker | FirestoreDailyUsageTracker | PostgresDailyUsageTracker


def create_usage_tracker(
    settings: Any,
    store: Optional[Any] = None,
) -> UsageTracker:
    """Create the configured daily AI usage tracker without falling back on DB errors."""
    max_user = getattr(settings, "max_user_daily_ai_requests", 10)
    if settings.session_store in ("memory", "sqlite"):
        return AIUsageTracker(
            max_daily_requests=settings.max_daily_ai_requests,
            max_user_daily_requests=max_user,
        )
    if settings.session_store == "firestore":
        client = getattr(store, "_client", None)
        return FirestoreDailyUsageTracker(
            collection_name=settings.ai_usage_collection,
            max_daily_requests=settings.max_daily_ai_requests,
            max_user_daily_requests=max_user,
            client=client,
        )
    if settings.session_store == "postgres":
        db = getattr(store, "_db", None)
        return PostgresDailyUsageTracker(
            database_url=getattr(settings, "database_url", None),
            max_daily_requests=settings.max_daily_ai_requests,
            max_user_daily_requests=max_user,
            connect_timeout=getattr(settings, "database_connect_timeout_seconds", 15),
            db=db,
        )
    raise ValueError(
        f"Unsupported SESSION_STORE '{settings.session_store}'. "
        "Expected 'memory', 'sqlite', 'firestore', or 'postgres'."
    )


def _extract_http_status(exc: Exception) -> Optional[int]:
    for attr in ("status_code", "code"):
        val = getattr(exc, attr, None)
        if isinstance(val, int):
            return val
    resp = getattr(exc, "response", None)
    if resp is not None:
        sc = getattr(resp, "status_code", None)
        if isinstance(sc, int):
            return sc
    msg = str(exc).lower()
    if "429" in msg or "rate limit" in msg or "resource_exhausted" in msg or "too many requests" in msg:
        return 429
    return None


def _extract_retry_after_seconds(
    exc: Exception,
    now_fn: Optional[Callable[[], datetime]] = None,
) -> Optional[float]:
    resp = getattr(exc, "response", None)
    headers = getattr(resp, "headers", None) if resp is not None else getattr(exc, "headers", None)
    if not headers or not isinstance(headers, Mapping):
        return None

    raw = headers.get("Retry-After")
    if raw is None:
        raw = headers.get("retry-after")
    if raw is None:
        return None

    text = str(raw).strip()
    if not text:
        return None

    # 1. Numeric seconds (e.g. "10" or "2.5")
    try:
        val = float(text)
        if math.isfinite(val) and val >= 0.0:
            return val
        return None
    except (TypeError, ValueError):
        pass

    # 2. HTTP-date format (RFC 7231 / RFC 9110)
    try:
        dt = parsedate_to_datetime(text)
    except (TypeError, ValueError, IndexError):
        return None
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    current = now_fn() if now_fn is not None else datetime.now(timezone.utc)
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)
    return max(0.0, (dt - current).total_seconds())


def _extract_tokens(response: Any) -> tuple[Optional[int], Optional[int]]:
    usage = getattr(response, "usage", None) or getattr(response, "usage_metadata", None)
    if usage is None:
        return None, None
    in_tok = (
        getattr(usage, "prompt_tokens", None)
        or getattr(usage, "input_tokens", None)
        or getattr(usage, "prompt_token_count", None)
    )
    out_tok = (
        getattr(usage, "completion_tokens", None)
        or getattr(usage, "output_tokens", None)
        or getattr(usage, "candidates_token_count", None)
    )
    return (
        int(in_tok) if isinstance(in_tok, int) else None,
        int(out_tok) if isinstance(out_tok, int) else None,
    )


def _classify_upstream_error(exc: Exception, status_code: Optional[int]) -> str:
    if status_code == 429:
        return "rate_limited"
    if status_code == 503:
        return "service_unavailable"
    if status_code in (401, 403):
        return "auth_error"
    if status_code == 400:
        return "invalid_request"
    if isinstance(exc, TimeoutError) or "timeout" in type(exc).__name__.lower():
        return "timeout"
    return "provider_error"


def _extract_request_id(exc: Exception) -> Optional[str]:
    direct = getattr(exc, "request_id", None)
    if isinstance(direct, str) and direct.strip():
        return direct.strip()[:64]
    resp = getattr(exc, "response", None)
    headers = getattr(resp, "headers", None) if resp is not None else getattr(exc, "headers", None)
    if not headers or not isinstance(headers, Mapping):
        return None
    for key in ("x-goog-request-id", "x-request-id", "request-id", "x-cloud-trace-context"):
        val = headers.get(key) or headers.get(key.upper())
        if isinstance(val, str) and val.strip():
            return val.strip()[:64]
    return None


def _extract_total_tokens(response: Any) -> Optional[int]:
    usage = getattr(response, "usage", None) or getattr(response, "usage_metadata", None)
    if usage is None:
        return None
    total = getattr(usage, "total_tokens", None) or getattr(usage, "total_token_count", None)
    return int(total) if isinstance(total, int) else None


def _sanitize_provider_error_detail(exc: Exception) -> str:
    """Return a short, secret-scrubbed summary of an upstream provider exception."""
    raw = getattr(exc, "message", None)
    if not isinstance(raw, str) or not raw.strip():
        raw = str(exc)
    first_line = raw.strip().splitlines()[0] if raw and raw.strip() else type(exc).__name__
    scrubbed = re.sub(r"AIza[0-9A-Za-z_-]{10,}", "[REDACTED_KEY]", first_line)
    scrubbed = re.sub(r"gsk_[0-9A-Za-z_-]{10,}", "[REDACTED_KEY]", scrubbed)
    scrubbed = re.sub(r"(?i)bearer\s+[0-9A-Za-z._-]+", "Bearer [REDACTED]", scrubbed)
    return scrubbed[:200]


def call_with_bounded_retry(
    fn: Callable[[], Any],
    *,
    provider: str,
    model_id: str,
    operation: str = "ai_request",
    automatic_continuation: Optional[bool] = None,
    tracker: Optional[UsageTracker] = None,
    max_retries: int = 1,
    max_retry_delay_seconds: float = 2.0,
    sleep_fn: Callable[[float], None] = time.sleep,
    now_fn: Optional[Callable[[], datetime]] = None,
    jitter_fn: Optional[Callable[[float, float], float]] = None,
) -> Any:
    """Execute an AI call with per-attempt daily slot reservation and bounded 429/503 retry."""
    attempts = 0
    rand_uniform = jitter_fn or random.uniform
    while True:
        if tracker is not None:
            tracker.reserve_daily_slot()
        attempt_num = attempts + 1
        start_ts = time.monotonic()
        try:
            response = fn()
            latency_ms = round((time.monotonic() - start_ts) * 1000.0, 1)
            in_tok, out_tok = _extract_tokens(response)
            total_tok = _extract_total_tokens(response)
            interaction_status = getattr(response, "status", None)
            logger.info(
                "AI provider success: provider=%s model=%s operation=%s status=%s "
                "app_status=%s latency_ms=%s attempts=%s automatic_continuation=%s "
                "in_tok=%s out_tok=%s total_tok=%s",
                provider,
                model_id,
                operation,
                200,
                interaction_status if isinstance(interaction_status, str) else "ok",
                latency_ms,
                attempt_num,
                automatic_continuation if automatic_continuation is not None else "unknown",
                in_tok if in_tok is not None else "none",
                out_tok if out_tok is not None else "none",
                total_tok if total_tok is not None else "none",
            )
            if tracker is not None:
                tracker.record_usage(
                    provider=provider,
                    model_id=model_id,
                    http_status=200,
                    rate_limited=False,
                    input_tokens=in_tok,
                    output_tokens=out_tok,
                )
            return response
        except Exception as exc:
            latency_ms = round((time.monotonic() - start_ts) * 1000.0, 1)
            status_code = _extract_http_status(exc)
            category = _classify_upstream_error(exc, status_code)
            request_id = _extract_request_id(exc)
            if status_code in (429, 503):
                is_rate_limit = status_code == 429
                if tracker is not None:
                    tracker.record_usage(
                        provider=provider,
                        model_id=model_id,
                        http_status=status_code,
                        rate_limited=is_rate_limit,
                    )
                retry_after = _extract_retry_after_seconds(exc, now_fn=now_fn)
                logger.warning(
                    "AI provider error: provider=%s model=%s status=%s exc=%s category=%s "
                    "request_id=%s retry_after_s=%s latency_ms=%s attempt=%s",
                    provider,
                    model_id,
                    status_code,
                    type(exc).__name__,
                    category,
                    request_id or "none",
                    f"{retry_after:.1f}" if retry_after is not None else "none",
                    latency_ms,
                    attempt_num,
                )
                if retry_after is not None and retry_after > max_retry_delay_seconds:
                    if is_rate_limit:
                        raise AIRateLimitError(
                            f"{provider.capitalize()} free-tier rate limit reached (HTTP 429; "
                            f"Retry-After {retry_after:.1f}s exceeds permitted wait). "
                            "Please wait before retrying."
                        ) from exc
                    raise AIProviderUnavailableError(
                        f"{provider.capitalize()} service temporarily unavailable (HTTP 503; "
                        f"Retry-After {retry_after:.1f}s exceeds permitted wait). "
                        "Please try again shortly."
                    ) from exc
                if attempts < max_retries:
                    attempts += 1
                    if retry_after is not None:
                        delay = retry_after
                    elif is_rate_limit:
                        delay = min(0.5, max_retry_delay_seconds)
                    else:
                        base = 0.5 * (2 ** (attempts - 1))
                        jitter = max(0.0, float(rand_uniform(0.0, 0.25)))
                        delay = min(base + jitter, max_retry_delay_seconds)
                    if delay > 0:
                        sleep_fn(delay)
                    continue
                if is_rate_limit:
                    raise AIRateLimitError(
                        f"{provider.capitalize()} free-tier rate limit reached (HTTP 429). "
                        "Please wait before retrying."
                    ) from exc
                raise AIProviderUnavailableError(
                    f"{provider.capitalize()} service temporarily unavailable (HTTP 503). "
                    "Please try again shortly."
                ) from exc
            detail = _sanitize_provider_error_detail(exc)
            logger.warning(
                "AI provider failure: provider=%s model=%s status=%s exc=%s category=%s "
                "request_id=%s latency_ms=%s attempt=%s detail=%s",
                provider,
                model_id,
                status_code or 500,
                type(exc).__name__,
                category,
                request_id or "none",
                latency_ms,
                attempt_num,
                detail,
            )
            if tracker is not None:
                tracker.record_usage(
                    provider=provider,
                    model_id=model_id,
                    http_status=status_code or 500,
                    rate_limited=False,
                )
            raise
