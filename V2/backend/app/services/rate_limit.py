import hashlib
import math
import threading
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Optional, Protocol

from app.core.config import Settings


class RateLimitExceededError(RuntimeError):
    """Raised when a user exceeds the per-window endpoint rate limit."""


class RateLimitStoreUnavailableError(RuntimeError):
    """Raised when the persistent rate-limit store cannot be reached."""


class RateLimitIdentityError(RuntimeError):
    """Raised when a rate-limit operation has no verified identity."""


def _user_bucket_key(user_id: Optional[str]) -> str:
    raw = (user_id or "").strip()
    if not raw:
        raise RateLimitIdentityError("A verified identity is required for rate limiting.")
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]


class RateLimiter(Protocol):
    """Abstract rate limiter for expensive API endpoints."""

    def check_and_consume(self, *, user_id: Optional[str], action: str) -> None: ...


class InMemoryRateLimiter:
    """Thread-safe fixed-window in-memory rate limiter (local development only)."""

    def __init__(
        self,
        *,
        enabled: bool = True,
        window_seconds: int = 60,
        max_requests: int = 10,
        now_fn: Optional[Callable[[], datetime]] = None,
    ) -> None:
        self._enabled = enabled
        self._window_seconds = max(1, int(window_seconds))
        self._max_requests = max(1, int(max_requests))
        self._now_fn = now_fn or (lambda: datetime.now(timezone.utc))
        self._lock = threading.Lock()
        self._buckets: dict[str, int] = {}

    def check_and_consume(self, *, user_id: Optional[str], action: str) -> None:
        if not self._enabled:
            return
        now = self._now_fn()
        if now.tzinfo is None:
            now = now.replace(tzinfo=timezone.utc)
        window_id = int(math.floor(now.timestamp() / self._window_seconds))
        key = f"{_user_bucket_key(user_id)}:{action}:{window_id}"

        with self._lock:
            current = self._buckets.get(key, 0)
            if current >= self._max_requests:
                raise RateLimitExceededError(
                    f"Rate limit exceeded for {action}. Please wait before retrying."
                )
            self._buckets[key] = current + 1


class FirestoreRateLimiter:
    """Atomic Firestore-backed fixed-window rate limiter for multi-instance Cloud Run."""

    def __init__(
        self,
        *,
        collection_name: str = "ai_rate_limits",
        enabled: bool = True,
        window_seconds: int = 60,
        max_requests: int = 10,
        client: Optional[Any] = None,
        now_fn: Optional[Callable[[], datetime]] = None,
    ) -> None:
        self._collection_name = collection_name
        self._enabled = enabled
        self._window_seconds = max(1, int(window_seconds))
        self._max_requests = max(1, int(max_requests))
        self._now_fn = now_fn or (lambda: datetime.now(timezone.utc))

        if client is not None:
            self._client = client
        else:
            try:
                from google.cloud import firestore  # type: ignore

                self._client = firestore.Client()
            except Exception as exc:
                raise RateLimitStoreUnavailableError(
                    "Firestore rate-limit store is configured but unavailable."
                ) from exc

    def check_and_consume(self, *, user_id: Optional[str], action: str) -> None:
        if not self._enabled:
            return

        now = self._now_fn()
        if now.tzinfo is None:
            now = now.replace(tzinfo=timezone.utc)
        window_id = int(math.floor(now.timestamp() / self._window_seconds))
        doc_id = f"{_user_bucket_key(user_id)}__{action}__{window_id}"
        expires_at = now + timedelta(seconds=self._window_seconds * 2)

        try:
            from google.cloud import firestore  # type: ignore

            doc_ref = self._client.collection(self._collection_name).document(doc_id)
            transaction = self._client.transaction()

            @firestore.transactional
            def _consume_in_tx(tx: Any) -> int:
                snap = doc_ref.get(transaction=tx)
                current = int((snap.to_dict() or {}).get("count", 0)) if snap.exists else 0
                if current >= self._max_requests:
                    raise RateLimitExceededError(
                        f"Rate limit exceeded for {action}. Please wait before retrying."
                    )
                new_count = current + 1
                tx.set(
                    doc_ref,
                    {
                        "count": new_count,
                        "updated_at": now,
                        "expires_at": expires_at,
                    },
                )
                return new_count

            _consume_in_tx(transaction)
        except RateLimitExceededError:
            raise
        except Exception as exc:
            raise RateLimitStoreUnavailableError(
                f"Failed to enforce rate limit in Firestore: {type(exc).__name__}"
            ) from exc


def create_rate_limiter(settings: Settings, store: Optional[Any] = None) -> RateLimiter:
    """Create the configured rate limiter without falling back to memory in Firestore mode."""
    if settings.session_store in ("memory", "sqlite"):
        return InMemoryRateLimiter(
            enabled=settings.rate_limit_enabled,
            window_seconds=settings.rate_limit_window_seconds,
            max_requests=settings.rate_limit_max_requests,
        )
    if settings.session_store == "firestore":
        client = getattr(store, "_client", None)
        return FirestoreRateLimiter(
            collection_name=settings.ai_rate_limit_collection,
            enabled=settings.rate_limit_enabled,
            window_seconds=settings.rate_limit_window_seconds,
            max_requests=settings.rate_limit_max_requests,
            client=client,
        )
    raise ValueError(
        f"Unsupported SESSION_STORE '{settings.session_store}'. Expected 'memory' or 'firestore'."
    )
