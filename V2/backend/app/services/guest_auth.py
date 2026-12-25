import base64
import hashlib
import hmac
import secrets
import time
from collections.abc import Mapping
from typing import Callable, Optional

from app.core.config import Settings, is_production_environment


class GuestAuthConfigurationError(RuntimeError):
    """Raised when guest cookie signing secret is missing or invalid in production."""


class GuestAuthenticator:
    """Issues and verifies HMAC-SHA256 signed HttpOnly anonymous guest cookies."""

    def __init__(
        self,
        settings: Settings,
        *,
        clock_fn: Optional[Callable[[], float]] = None,
    ) -> None:
        self._cookie_name = settings.guest_cookie_name or "circuit_doc_guest"
        self._ttl_seconds = max(60, int(settings.guest_cookie_ttl_seconds))
        self._cookie_secure = bool(settings.guest_cookie_secure)
        self._clock_fn = clock_fn or time.time
        self._is_production = is_production_environment(settings.app_environment)

        raw_secret = (settings.guest_cookie_secret or "").strip()
        if raw_secret:
            if len(raw_secret.encode("utf-8")) < 32:
                raise GuestAuthConfigurationError(
                    "GUEST_COOKIE_SECRET must be at least 32 bytes."
                )
            self._secret_bytes = raw_secret.encode("utf-8")
        else:
            if not settings.iap_auth_required and (
                settings.session_store in ("firestore", "postgres") or self._is_production
            ):
                raise GuestAuthConfigurationError(
                    "GUEST_COOKIE_SECRET must be configured when running public Firestore or PostgreSQL mode."
                )
            # Local dev / test fallback: ephemeral per-process CSPRNG key (never hardcoded)
            self._secret_bytes = secrets.token_bytes(32)

        if (
            not settings.iap_auth_required
            and (
                settings.session_store in ("firestore", "postgres")
                or self._is_production
            )
            and not self._cookie_secure
        ):
            raise GuestAuthConfigurationError(
                "GUEST_COOKIE_SECURE=true is required for HTTPS public production deployments."
            )

    @property
    def cookie_name(self) -> str:
        return self._cookie_name

    @property
    def ttl_seconds(self) -> int:
        return self._ttl_seconds

    @property
    def cookie_secure(self) -> bool:
        return self._cookie_secure

    def _sign(self, payload: str) -> str:
        digest = hmac.new(
            self._secret_bytes, payload.encode("utf-8"), hashlib.sha256
        ).digest()
        return base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")

    def create_token(self, guest_id: Optional[str] = None) -> tuple[str, str]:
        """Generate a new (guest_id, signed_cookie_token) pair."""
        gid = guest_id or f"guest_{secrets.token_urlsafe(18)}"
        exp_ts = int(self._clock_fn()) + self._ttl_seconds
        payload = f"{gid}.{exp_ts}"
        sig = self._sign(payload)
        return gid, f"{payload}.{sig}"

    def verify_token(self, token: Optional[str]) -> Optional[str]:
        """Verify HMAC signature and expiration; return guest_id or None."""
        clean = (token or "").strip()
        if not clean:
            return None
        parts = clean.split(".")
        if len(parts) != 3:
            return None
        gid, exp_raw, sig = parts
        if not gid.startswith("guest_") or len(gid) < 16 or len(gid) > 80:
            return None
        try:
            exp_ts = int(exp_raw)
        except ValueError:
            return None
        if int(self._clock_fn()) >= exp_ts:
            return None

        expected_sig = self._sign(f"{gid}.{exp_ts}")
        if not hmac.compare_digest(expected_sig, sig):
            return None
        return gid

    def resolve_or_issue_guest(
        self, cookies: Mapping[str, str]
    ) -> tuple[str, Optional[str]]:
        """Return (guest_id, new_signed_token_if_issued)."""
        existing = self.verify_token(cookies.get(self._cookie_name))
        if existing is not None:
            return existing, None
        return self.create_token()
