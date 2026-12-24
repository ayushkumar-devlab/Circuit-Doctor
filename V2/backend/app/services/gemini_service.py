import base64
import logging
from dataclasses import dataclass
from typing import Any, Callable, Optional

from google import genai
from google.genai import types

from app.core.config import Settings, get_settings
from app.models.circuit import CircuitModel
from app.models.perception import CircuitPerceptionResponse
from app.prompts.templates import (
    CIRCUIT_PERCEPTION_SYSTEM_INSTRUCTION,
    build_perception_user_prompt,
)
from app.services.image_service import preprocess_circuit_image
from app.services.perception_validator import (
    PerceptionValidationError,
    validate_and_convert_perception,
)

logger = logging.getLogger(__name__)


class GeminiServiceError(RuntimeError):
    """Base error for Gemini perception failures."""


class GeminiConfigurationError(GeminiServiceError):
    """Raised when GEMINI_API_KEY or configuration is missing."""


class GeminiTimeoutError(GeminiServiceError):
    """Raised when a Gemini API request times out."""


@dataclass(frozen=True)
class CircuitPerceptionResult:
    """Validated perception output and unconfirmed CircuitModel."""

    perception: CircuitPerceptionResponse
    circuit_model: CircuitModel
    model_id: str


def _default_client_factory(api_key: str, timeout_seconds: float) -> genai.Client:
    timeout_ms = max(1000, int(timeout_seconds * 1000))
    return genai.Client(
        api_key=api_key,
        http_options=types.HttpOptions(
            timeout=timeout_ms,
            api_version="v1beta",
            retry_options=types.HttpRetryOptions(attempts=0),
        ),
    )


class GeminiService:
    """Gateway for all Gemini API calls using google-genai structured output."""

    def __init__(
        self,
        settings: Optional[Settings] = None,
        client_factory: Optional[Callable[[str, float], Any]] = None,
        usage_tracker: Optional[Any] = None,
    ) -> None:
        self._settings = settings or get_settings()
        self._client_factory = client_factory or _default_client_factory
        self._usage_tracker = usage_tracker

    def perceive_circuit(
        self,
        raw_image_bytes: bytes,
        problem_description: str,
    ) -> CircuitPerceptionResult:
        """Preprocess image safely, call Gemini with Pydantic response_schema, and validate."""
        if not self._settings.gemini_api_key:
            raise GeminiConfigurationError(
                "GEMINI_API_KEY environment variable is not set."
            )

        preprocessed = preprocess_circuit_image(
            raw_image_bytes,
            max_bytes=self._settings.max_image_bytes,
            max_pixels=getattr(self._settings, "max_image_pixels", 4_000_000),
            max_dimension=getattr(self._settings, "max_image_dimension", 4096),
        )

        client = self._client_factory(
            self._settings.gemini_api_key,
            self._settings.gemini_timeout_seconds,
        )

        user_prompt = build_perception_user_prompt(problem_description)
        encoded_image = base64.b64encode(preprocessed.data).decode("ascii")

        from app.services.ai_usage import (
            AIProviderUnavailableError,
            AIQuotaExceededError,
            AIRateLimitError,
            AIUsageStoreUnavailableError,
            _extract_http_status,
            _sanitize_provider_error_detail,
            call_with_bounded_retry,
        )

        try:
            response = call_with_bounded_retry(
                lambda: client.interactions.create(
                    model=self._settings.gemini_model_id,
                    input=[
                        {"type": "text", "text": user_prompt},
                        {
                            "type": "image",
                            "data": encoded_image,
                            "mime_type": preprocessed.mime_type,
                        },
                    ],
                    system_instruction=CIRCUIT_PERCEPTION_SYSTEM_INSTRUCTION,
                    generation_config={
                        "max_output_tokens": self._settings.gemini_max_output_tokens,
                    },
                    response_format={
                        "type": "text",
                        "mime_type": "application/json",
                        "schema": CircuitPerceptionResponse.model_json_schema(),
                    },
                    automatic_continuation=False,
                    store=False,
                ),
                provider="gemini",
                model_id=self._settings.gemini_model_id,
                operation="perception",
                automatic_continuation=False,
                tracker=self._usage_tracker,
                max_retries=self._settings.max_ai_retries,
                max_retry_delay_seconds=self._settings.max_retry_delay_seconds,
            )
        except (
            AIProviderUnavailableError,
            AIQuotaExceededError,
            AIRateLimitError,
            AIUsageStoreUnavailableError,
        ):
            raise
        except TimeoutError as exc:
            logger.warning("Gemini request timed out.")
            raise GeminiTimeoutError("Gemini API request timed out.") from exc
        except Exception as exc:
            msg = str(exc).lower()
            if "timeout" in msg or "timed out" in msg or "deadline" in msg:
                logger.warning("Gemini request timed out.")
                raise GeminiTimeoutError("Gemini API request timed out.") from exc
            status_code = _extract_http_status(exc)
            detail = _sanitize_provider_error_detail(exc)
            logger.warning(
                "Gemini API call failed: exc=%s status=%s detail=%s",
                type(exc).__name__,
                status_code or "unknown",
                detail,
            )
            raise GeminiServiceError(f"Gemini API call failed: {type(exc).__name__}") from exc

        raw_payload = getattr(response, "output_text", None)
        if not raw_payload:
            raw_payload = getattr(response, "parsed", None) or getattr(response, "text", None)

        if raw_payload is None or (isinstance(raw_payload, str) and not raw_payload.strip()):
            raise GeminiServiceError("Gemini returned an empty response.")

        try:
            perception, circuit_model = validate_and_convert_perception(raw_payload)
        except PerceptionValidationError as exc:
            raise GeminiServiceError(f"Invalid structured output from Gemini: {exc}") from exc

        return CircuitPerceptionResult(
            perception=perception,
            circuit_model=circuit_model,
            model_id=self._settings.gemini_model_id,
        )
