import base64
import logging
from typing import Any, Callable, Optional

import groq

from app.core.config import Settings, get_settings
from app.models.perception import CircuitPerceptionResponse
from app.prompts.templates import (
    CIRCUIT_PERCEPTION_SYSTEM_INSTRUCTION,
    build_perception_user_prompt,
)
from app.services.gemini_service import (
    CircuitPerceptionResult,
    GeminiConfigurationError,
    GeminiServiceError,
    GeminiTimeoutError,
)
from app.services.image_service import preprocess_circuit_image
from app.services.perception_validator import (
    PerceptionValidationError,
    validate_and_convert_perception,
)

logger = logging.getLogger(__name__)


def _default_groq_client_factory(api_key: str, timeout_seconds: float) -> groq.Groq:
    return groq.Groq(api_key=api_key, timeout=timeout_seconds, max_retries=0)


class GroqService:
    """Experimental Groq provider adapter (Preview model e.g. qwen/qwen3.8-27b).

    Isolated from GeminiService; validates all outputs through existing Pydantic schemas
    and never falls back to another provider on failure.
    """

    def __init__(
        self,
        settings: Optional[Settings] = None,
        client_factory: Optional[Callable[[str, float], Any]] = None,
        usage_tracker: Optional[Any] = None,
    ) -> None:
        self._settings = settings or get_settings()
        self._client_factory = client_factory or _default_groq_client_factory
        self._usage_tracker = usage_tracker

    def _require_client(self) -> Any:
        if not self._settings.groq_api_key:
            raise GeminiConfigurationError("GROQ_API_KEY environment variable is not set.")
        return self._client_factory(
            self._settings.groq_api_key,
            self._settings.gemini_timeout_seconds,
        )

    @staticmethod
    def _extract_message_content(response: Any) -> str:
        choices = getattr(response, "choices", None)
        if not choices:
            raise GeminiServiceError("Groq returned an empty choices list.")
        message = getattr(choices[0], "message", None)
        content = getattr(message, "content", None)
        if not isinstance(content, str) or not content.strip():
            raise GeminiServiceError("Groq returned an empty response.")
        return content

    def perceive_circuit(
        self,
        raw_image_bytes: bytes,
        problem_description: str,
    ) -> CircuitPerceptionResult:
        """Preprocess image safely, call Groq multimodal chat completion, and validate."""
        client = self._require_client()
        preprocessed = preprocess_circuit_image(
            raw_image_bytes,
            max_bytes=self._settings.max_image_bytes,
            max_pixels=getattr(self._settings, "max_image_pixels", 4_000_000),
            max_dimension=getattr(self._settings, "max_image_dimension", 4096),
        )
        encoded_image = base64.b64encode(preprocessed.data).decode("ascii")
        user_prompt = build_perception_user_prompt(problem_description)

        from app.services.ai_usage import (
            AIProviderUnavailableError,
            AIQuotaExceededError,
            AIRateLimitError,
            AIUsageStoreUnavailableError,
            call_with_bounded_retry,
        )

        try:
            response = call_with_bounded_retry(
                lambda: client.chat.completions.create(
                    model=self._settings.groq_model_id,
                    messages=[
                        {"role": "system", "content": CIRCUIT_PERCEPTION_SYSTEM_INSTRUCTION},
                        {
                            "role": "user",
                            "content": [
                                {"type": "text", "text": user_prompt},
                                {
                                    "type": "image_url",
                                    "image_url": {
                                        "url": f"data:{preprocessed.mime_type};base64,{encoded_image}"
                                    },
                                },
                            ],
                        },
                    ],
                    temperature=0.1,
                    max_completion_tokens=self._settings.gemini_max_output_tokens,
                    response_format={
                        "type": "json_schema",
                        "json_schema": {
                            "name": "circuit_perception",
                            "schema": CircuitPerceptionResponse.model_json_schema(),
                        },
                    },
                ),
                provider="groq",
                model_id=self._settings.groq_model_id,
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
            logger.warning("Groq perception request timed out.")
            raise GeminiTimeoutError("Groq API request timed out.") from exc
        except Exception as exc:
            msg = str(exc).lower()
            if "timeout" in msg or "timed out" in msg or "deadline" in msg:
                logger.warning("Groq perception request timed out.")
                raise GeminiTimeoutError("Groq API request timed out.") from exc
            logger.warning("Groq API call failed: %s", type(exc).__name__)
            raise GeminiServiceError(f"Groq API call failed: {type(exc).__name__}") from exc

        raw_payload = self._extract_message_content(response)
        try:
            perception, circuit_model = validate_and_convert_perception(raw_payload)
        except PerceptionValidationError as exc:
            raise GeminiServiceError(f"Invalid structured output from Groq: {exc}") from exc

        return CircuitPerceptionResult(
            perception=perception,
            circuit_model=circuit_model,
            model_id=self._settings.groq_model_id,
        )

    def generate_structured_json(
        self,
        *,
        system_instruction: str,
        user_prompt: str,
        schema: type[Any],
        schema_name: str,
    ) -> str:
        """Call Groq chat completions with structured JSON schema output."""
        from app.services.ai_usage import (
            AIProviderUnavailableError,
            AIQuotaExceededError,
            AIRateLimitError,
            AIUsageStoreUnavailableError,
            call_with_bounded_retry,
        )

        client = self._require_client()
        try:
            response = call_with_bounded_retry(
                lambda: client.chat.completions.create(
                    model=self._settings.groq_model_id,
                    messages=[
                        {"role": "system", "content": system_instruction},
                        {"role": "user", "content": user_prompt},
                    ],
                    temperature=0.1,
                    max_completion_tokens=self._settings.gemini_max_output_tokens,
                    response_format={
                        "type": "json_schema",
                        "json_schema": {
                            "name": schema_name,
                            "schema": schema.model_json_schema(),
                        },
                    },
                ),
                provider="groq",
                model_id=self._settings.groq_model_id,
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
            raise GeminiTimeoutError("Groq diagnostic request timed out.") from exc
        except Exception as exc:
            msg = str(exc).lower()
            if "timeout" in msg or "timed out" in msg or "deadline" in msg:
                raise GeminiTimeoutError("Groq diagnostic request timed out.") from exc
            raise GeminiServiceError(
                f"Groq diagnostic request failed: {type(exc).__name__}"
            ) from exc

        return self._extract_message_content(response)
