import math
import threading
import time
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Callable, Optional
from urllib.parse import urlsplit

import httpx
from google.auth import exceptions as google_auth_exceptions
from google.auth import jwt as google_jwt

from app.core.config import Settings

IAP_ISSUER = "https://cloud.google.com/iap"
DEFAULT_IAP_CERTS_URL = "https://www.gstatic.com/iap/verify/public_key"
MAX_IAP_TOKEN_LIFETIME_SECONDS = 660
CLOCK_SKEW_SECONDS = 30


class IAPAuthError(RuntimeError):
    """Base error for IAP authentication failures."""


class IAPUnauthorizedError(IAPAuthError):
    """Raised when IAP authentication is required but missing or invalid."""


class IAPConfigurationError(IAPAuthError):
    """Raised when IAP authentication is enabled without required configuration."""


@dataclass(frozen=True)
class AuthenticatedUser:
    """Verified user identity derived strictly from signed IAP JWT claims."""

    sub: str


def _validate_iap_certs_url(url: str) -> None:
    parsed = urlsplit((url or "").strip())
    if (
        parsed.scheme != "https"
        or parsed.netloc != "www.gstatic.com"
        or parsed.path != "/iap/verify/public_key"
        or parsed.query
        or parsed.fragment
    ):
        raise IAPConfigurationError(
            "IAP certificate URL must be Google's official HTTPS IAP public-key endpoint."
        )


def _default_certs_fetcher(
    url: str,
    *,
    transport: Optional[httpx.BaseTransport] = None,
) -> tuple[dict[str, str], Optional[int]]:
    """Fetch Google's official IAP public keys mapping {kid: PEM} without redirects."""
    _validate_iap_certs_url(url)
    try:
        with httpx.Client(
            timeout=5.0,
            follow_redirects=False,
            transport=transport,
        ) as client:
            resp = client.get(url)
    except httpx.TimeoutException as exc:
        raise IAPConfigurationError("Timed out retrieving IAP public keys.") from exc
    except httpx.HTTPError as exc:
        raise IAPConfigurationError("Failed to retrieve IAP public keys.") from exc

    if resp.is_redirect or (300 <= resp.status_code < 400):
        raise IAPConfigurationError("Redirect response rejected for IAP public keys.")
    if resp.status_code != 200:
        raise IAPConfigurationError("Unexpected HTTP status retrieving IAP public keys.")

    try:
        data = resp.json()
    except Exception as exc:
        raise IAPConfigurationError("Malformed IAP public keys response.") from exc

    if not isinstance(data, dict) or not data or not all(
        isinstance(k, str) and k.strip() and isinstance(v, str) and v.strip()
        for k, v in data.items()
    ):
        raise IAPConfigurationError("Unexpected IAP public keys response format.")

    max_age: Optional[int] = None
    cc = resp.headers.get("cache-control", "")
    for part in cc.split(","):
        part = part.strip().lower()
        if part.startswith("max-age="):
            try:
                max_age = max(1, int(part.split("=", 1)[1]))
            except ValueError:
                pass
    return data, max_age


class IAPAuthenticator:
    """Verifies Cloud Run direct IAP X-Goog-IAP-JWT-Assertion ES256 JWTs."""

    def __init__(
        self,
        settings: Settings,
        *,
        certs_fetcher: Optional[Callable[[str], tuple[dict[str, str], Optional[int]]]] = None,
        clock_fn: Optional[Callable[[], float]] = None,
    ) -> None:
        self._required = bool(settings.iap_auth_required)
        self._audience = (settings.iap_jwt_audience or "").strip() or None
        self._certs_url = settings.iap_certs_url or DEFAULT_IAP_CERTS_URL
        self._default_cache_ttl = max(60, int(settings.iap_certs_cache_ttl_seconds))
        self._certs_fetcher = certs_fetcher or _default_certs_fetcher
        self._clock_fn = clock_fn or time.time
        self._lock = threading.Lock()
        self._cached_certs: dict[str, str] = {}
        self._cache_expires_at: float = 0.0

    @property
    def required(self) -> bool:
        return self._required

    def _get_certs(self, *, force_refresh: bool = False) -> dict[str, str]:
        now = self._clock_fn()
        with self._lock:
            if not force_refresh and self._cached_certs and now < self._cache_expires_at:
                return dict(self._cached_certs)

        try:
            certs, max_age = self._certs_fetcher(self._certs_url)
        except IAPAuthError:
            raise
        except Exception as exc:
            raise IAPConfigurationError(
                f"Failed to retrieve IAP public keys: {type(exc).__name__}"
            ) from exc

        ttl = min(max_age, self._default_cache_ttl) if max_age is not None else self._default_cache_ttl
        with self._lock:
            self._cached_certs = dict(certs)
            self._cache_expires_at = self._clock_fn() + max(1, ttl)
            return dict(self._cached_certs)

    def verify_jwt(self, token: str) -> AuthenticatedUser:
        """Verify ES256 signature, key ID, issuer, audience, and timestamps."""
        if not self._audience:
            raise IAPConfigurationError(
                "IAP_JWT_AUDIENCE must be configured when IAP_AUTH_REQUIRED=true."
            )

        clean_token = (token or "").strip()
        if not clean_token:
            raise IAPUnauthorizedError("Missing IAP authentication assertion.")

        try:
            header = google_jwt.decode_header(clean_token)
        except Exception as exc:
            raise IAPUnauthorizedError("Malformed IAP JWT header.") from exc

        alg = header.get("alg")
        if alg != "ES256":
            raise IAPUnauthorizedError("Unsupported IAP JWT signature algorithm.")

        kid = header.get("kid")
        if not isinstance(kid, str) or not kid.strip():
            raise IAPUnauthorizedError("Missing IAP JWT key ID.")

        certs = self._get_certs(force_refresh=False)
        if kid not in certs:
            # Key rotation handling: refresh public keys once on unknown kid
            certs = self._get_certs(force_refresh=True)
            if kid not in certs:
                raise IAPUnauthorizedError("Unknown IAP JWT signing key ID.")

        try:
            payload: Mapping[str, Any] = google_jwt.decode(
                clean_token,
                certs=certs,
                verify=True,
                audience=self._audience,
                clock_skew_in_seconds=CLOCK_SKEW_SECONDS,
            )
        except (google_auth_exceptions.GoogleAuthError, ValueError) as exc:
            raise IAPUnauthorizedError("Invalid or expired IAP JWT.") from exc

        exp = payload.get("exp")
        iat = payload.get("iat")
        if (
            isinstance(exp, bool)
            or isinstance(iat, bool)
            or not isinstance(exp, (int, float))
            or not isinstance(iat, (int, float))
            or not math.isfinite(exp)
            or not math.isfinite(iat)
        ):
            raise IAPUnauthorizedError("IAP JWT is missing required timestamp claims.")

        if exp <= iat or (exp - iat) > MAX_IAP_TOKEN_LIFETIME_SECONDS:
            raise IAPUnauthorizedError("IAP JWT lifetime exceeds maximum allowed duration.")

        if payload.get("iss") != IAP_ISSUER:
            raise IAPUnauthorizedError("Invalid IAP JWT issuer.")

        sub = payload.get("sub")
        if not isinstance(sub, str) or not sub.strip():
            raise IAPUnauthorizedError("IAP JWT is missing subject identity.")

        return AuthenticatedUser(sub=sub.strip())

    def authenticate_headers(
        self, headers: Mapping[str, str]
    ) -> Optional[AuthenticatedUser]:
        """Authenticate request headers when IAP_AUTH_REQUIRED=true; never trusts unsigned headers."""
        if not self._required:
            return None
        if not self._audience:
            raise IAPConfigurationError(
                "IAP_JWT_AUDIENCE must be configured when IAP_AUTH_REQUIRED=true."
            )

        assertion: Optional[str] = None
        for k, v in headers.items():
            if k.lower() == "x-goog-iap-jwt-assertion":
                assertion = v
                break

        if not assertion or not assertion.strip():
            raise IAPUnauthorizedError("Missing X-Goog-IAP-JWT-Assertion header.")

        return self.verify_jwt(assertion)
