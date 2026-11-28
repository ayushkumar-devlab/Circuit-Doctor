import logging
import math
import random
import threading
import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Any, Callable, Optional

from app.services.gemini_service import GeminiServiceError

logger = logging.getLogger(__name__)


class AIQuotaExceededError(GeminiServiceError):
    """Raised when application-level session or daily AI request budget is exhausted."""


class AIRateLimitError(GeminiServiceError):
    """Raised when the upstream AI provider returns HTTP 429 / rate limit."""


class AIProviderUnavailableError(GeminiServiceError):
    """Raised when the upstream AI provider returns HTTP 503 / service unavailable."""


class AIUsageStoreUnavailableError(RuntimeError):
    """Raised when the persistent daily AI usage store cannot be reached or fails."""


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
        now_fn: Optional[Callable[[], datetime]] = None,
    ) -> None:
        self._max_daily_requests = max(1, max_daily_requests)
        self._now_fn = now_fn or (lambda: datetime.now(timezone.utc))
        self._lock = threading.Lock()
        self._current_day: date = self._now_fn().date()
        self._daily_count: int = 0
        self._records: list[AIUsageRecord] = []

    def _rollover_if_needed(self) -> None:
        today = self._now_fn().date()
        if today != self._current_day:
            self._current_day = today
            self._daily_count = 0

    def reserve_daily_slot(self) -> int:
        """Reserve one request from the daily application budget or fail clearly."""
        with self._lock:
            self._rollover_if_needed()
            if self._daily_count >= self._max_daily_requests:
                raise AIQuotaExceededError(
                    f"Daily application AI request budget ({self._max_daily_requests}) exhausted. "
                    "Free-tier safety cap prevents further AI calls today."
                )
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
        client: Optional[Any] = None,
        now_fn: Optional[Callable[[], datetime]] = None,
    ) -> None:
        self._collection_name = collection_name
        self._max_daily_requests = max(1, max_daily_requests)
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

    def reserve_daily_slot(self) -> int:
        """Atomically reserve one daily AI slot in Firestore using a transaction."""
        now = self._now_fn()
        if now.tzinfo is None:
            now = now.replace(tzinfo=timezone.utc)
        day_key = now.astimezone(timezone.utc).date().isoformat()

        try:
            from google.cloud import firestore  # type: ignore

            doc_ref = self._client.collection(self._collection_name).document(day_key)
            transaction = self._client.transaction()

            @firestore.transactional
            def _reserve_in_tx(tx: Any) -> int:
                snap = doc_ref.get(transaction=tx)
                current = int((snap.to_dict() or {}).get("count", 0)) if snap.exists else 0
                if current >= self._max_daily_requests:
                    raise AIQuotaExceededError(
                        f"Daily application AI request budget ({self._max_daily_requests}) exhausted. "
                        "Free-tier safety cap prevents further AI calls today."
                    )
                new_count = current + 1
                tx.set(
                    doc_ref,
                    {
                        "count": new_count,
                        "updated_at": now,
                        "schema_version": 1,
                    },
                )
                return new_count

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


def create_usage_tracker(
    settings: Any,
    store: Optional[Any] = None,
) -> AIUsageTracker | FirestoreDailyUsageTracker:
    """Create the configured daily AI usage tracker without falling back on Firestore errors."""
    if settings.session_store == "memory":
        return AIUsageTracker(max_daily_requests=settings.max_daily_ai_requests)
    if settings.session_store == "firestore":
        client = getattr(store, "_client", None)
        return FirestoreDailyUsageTracker(
            collection_name=settings.ai_usage_collection,
            max_daily_requests=settings.max_daily_ai_requests,
            client=client,
        )
    raise ValueError(
        f"Unsupported SESSION_STORE '{settings.session_store}'. Expected 'memory' or 'firestore'."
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


def call_with_bounded_retry(
    fn: Callable[[], Any],
    *,
    provider: str,
    model_id: str,
    tracker: Optional[AIUsageTracker | FirestoreDailyUsageTracker] = None,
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
        try:
            response = fn()
            in_tok, out_tok = _extract_tokens(response)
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
            status_code = _extract_http_status(exc)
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
            if tracker is not None:
                tracker.record_usage(
                    provider=provider,
                    model_id=model_id,
                    http_status=status_code or 500,
                    rate_limited=False,
                )
            raise
