import hashlib
import logging
import re
from pathlib import Path
from typing import Any, Callable, Optional

from google import genai
from google.genai import types
from pypdf import PdfReader

from app.core.config import Settings, get_settings
from app.models.knowledge import (
    DocumentMetadata,
    KnowledgeChunk,
    KnowledgeSourceType,
    RetrievedChunk,
)
from app.reference_packs.ne555_astable import (
    NE555_DATASHEET_REF,
    NE555_LIMITS,
    NE555_PINS,
)
from app.services.ai_usage import (
    AIProviderUnavailableError,
    AIQuotaExceededError,
    AIRateLimitError,
    AIUsageIdentityError,
    AIUsageStoreUnavailableError,
    UsageTracker,
    call_with_bounded_retry,
    scoped_usage_user,
)
from app.services.knowledge_store import (
    KnowledgeDimensionError,
    KnowledgeLockTimeoutError,
    KnowledgeStore,
    KnowledgeStoreError,
    PostgresKnowledgeStore,
    create_knowledge_store,
)

logger = logging.getLogger(__name__)

_HEADING_PATTERN = re.compile(
    r"^(?:section\s+\d+(?:\.\d+)*[:.\s].+|figure\s+\d+[-.\d]*[:.\s].+|table\s+\d+[-.\d]*[:.\s].+|[A-Z][A-Za-z0-9\s/()-]{3,70})$",
    re.IGNORECASE,
)


class RAGServiceError(RuntimeError):
    """Base error for Phase 1 RAG ingestion and retrieval."""


class KnowledgeDocumentNotFoundError(RAGServiceError):
    """Raised when a requested datasheet PDF file does not exist."""


class EmbeddingUnavailableError(RAGServiceError):
    """Raised when Gemini embedding generation is unconfigured or unavailable."""


def _default_genai_client_factory(api_key: str, timeout_seconds: float) -> genai.Client:
    timeout_ms = max(1000, int(timeout_seconds * 1000))
    return genai.Client(
        api_key=api_key,
        http_options=types.HttpOptions(
            timeout=timeout_ms,
            retry_options=types.HttpRetryOptions(attempts=0),
        ),
    )


def extract_pdf_pages(pdf_path: str | Path) -> list[tuple[int, str]]:
    """Extract 1-indexed (page_number, text) pairs from a PDF file using pypdf."""
    path = Path(pdf_path)
    if not path.is_file():
        raise KnowledgeDocumentNotFoundError(f"Datasheet PDF not found: {path.name}")

    try:
        reader = PdfReader(str(path))
    except Exception as exc:
        raise RAGServiceError(f"Failed to read PDF '{path.name}': {type(exc).__name__}") from exc

    pages: list[tuple[int, str]] = []
    for page_num, page in enumerate(reader.pages, start=1):
        raw_text = page.extract_text() or ""
        cleaned_lines = [line.strip() for line in raw_text.splitlines() if line.strip()]
        text = "\n".join(cleaned_lines).strip()
        if text:
            pages.append((page_num, text))

    if not pages:
        raise RAGServiceError(f"PDF '{path.name}' contains no extractable text.")
    return pages


def _looks_like_heading(line: str) -> bool:
    stripped = line.strip()
    if len(stripped) < 4 or len(stripped) > 85:
        return False
    if stripped.endswith(".") and not stripped.lower().startswith(("section ", "figure ", "table ")):
        return False
    return bool(_HEADING_PATTERN.match(stripped))


def chunk_text_with_headings(
    text: str,
    *,
    max_chars: int = 1200,
    overlap_chars: int = 150,
) -> list[tuple[Optional[str], str]]:
    """Split text into heading-aware chunks with bounded character overlap."""
    clean = text.strip()
    if not clean:
        return []

    max_len = max(100, int(max_chars))
    overlap = max(0, min(int(overlap_chars), max_len // 2))

    # Group lines into sections keyed by detected headings
    sections: list[tuple[Optional[str], str]] = []
    current_heading: Optional[str] = None
    buffer: list[str] = []

    for line in clean.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        if _looks_like_heading(stripped):
            if buffer:
                sections.append((current_heading, "\n".join(buffer)))
                buffer = []
            current_heading = stripped
        else:
            buffer.append(stripped)

    if buffer:
        sections.append((current_heading, "\n".join(buffer)))
    elif current_heading is not None and not sections:
        sections.append((current_heading, current_heading))

    chunks: list[tuple[Optional[str], str]] = []
    for heading, body in sections:
        full_block = f"{heading}\n{body}" if heading and not body.startswith(heading) else body
        if len(full_block) <= max_len:
            chunks.append((heading, full_block))
            continue

        start = 0
        text_len = len(full_block)
        while start < text_len:
            end = min(start + max_len, text_len)
            if end < text_len:
                min_split = start + max(1, (end - start) // 3)
                split_at = full_block.rfind("\n", min_split, end)
                if split_at <= start:
                    split_at = full_block.rfind(" ", min_split, end)
                if split_at > start:
                    end = split_at
            piece = full_block[start:end].strip()
            if piece:
                chunks.append((heading, piece))
            if end >= text_len:
                break
            next_start = max(0, end - overlap)
            if next_start <= start:
                next_start = end
            start = next_start

    return chunks


class RAGService:
    """Phase 1 RAG ingestion, embedding cache, and semantic retrieval service."""

    def __init__(
        self,
        *,
        settings: Optional[Settings] = None,
        store: Optional[KnowledgeStore] = None,
        usage_tracker: Optional[UsageTracker] = None,
        client_factory: Optional[Callable[[str, float], Any]] = None,
        embed_fn: Optional[Callable[[str, str, int], list[float]]] = None,
        sleep_fn: Optional[Callable[[float], None]] = None,
    ) -> None:
        self._settings = settings or get_settings()
        self._model_id = self._settings.gemini_embedding_model
        self._dimensions = self._settings.gemini_embedding_dimensions
        self._store = store or create_knowledge_store(self._settings)
        self._usage_tracker = usage_tracker
        self._client_factory = client_factory or _default_genai_client_factory
        self._embed_fn = embed_fn
        self._sleep_fn = sleep_fn

    @property
    def store(self) -> KnowledgeStore:
        return self._store

    @property
    def usage_tracker(self) -> Optional[UsageTracker]:
        return self._usage_tracker

    def _cache_key(self, text: str) -> str:
        digest = hashlib.sha256(text.strip().encode("utf-8")).hexdigest()
        return f"{self._model_id}:{self._dimensions}:{digest}"

    def embed_text(self, text: str) -> list[float]:
        """Generate or retrieve a cached embedding vector with strict dimension validation."""
        clean = text.strip()
        if not clean:
            raise ValueError("Cannot embed empty text.")

        key = self._cache_key(clean)
        cached = self._store.get_cached_embedding(key)
        if cached is not None:
            return cached

        retry_kwargs: dict[str, Any] = {
            "provider": "gemini",
            "model_id": self._model_id,
            "operation": "embedding",
            "automatic_continuation": False,
            "tracker": self._usage_tracker,
            "max_retries": self._settings.max_ai_retries,
            "max_retry_delay_seconds": self._settings.max_retry_delay_seconds,
        }
        if self._sleep_fn is not None:
            retry_kwargs["sleep_fn"] = self._sleep_fn

        if self._embed_fn is not None:
            try:
                vector = call_with_bounded_retry(
                    lambda: self._embed_fn(clean, self._model_id, self._dimensions),
                    **retry_kwargs,
                )
            except (
                KnowledgeDimensionError,
                AIProviderUnavailableError,
                AIQuotaExceededError,
                AIRateLimitError,
                AIUsageStoreUnavailableError,
                AIUsageIdentityError,
            ):
                raise
            except Exception as exc:
                raise EmbeddingUnavailableError(
                    f"Embedding provider failed: {type(exc).__name__}"
                ) from exc
        else:
            api_key = (self._settings.gemini_api_key or "").strip()
            if not api_key:
                raise EmbeddingUnavailableError(
                    "GEMINI_API_KEY is required for Gemini embedding generation."
                )
            try:
                client = self._client_factory(api_key, self._settings.gemini_timeout_seconds)
                kwargs: dict[str, Any] = {
                    "model": self._model_id,
                    "contents": clean,
                }
                if self._dimensions != 3072:
                    kwargs["config"] = types.EmbedContentConfig(
                        output_dimensionality=self._dimensions
                    )
                response = call_with_bounded_retry(
                    lambda: client.models.embed_content(**kwargs),
                    **retry_kwargs,
                )
                embeddings = getattr(response, "embeddings", None) or []
                if not embeddings:
                    raise EmbeddingUnavailableError("Gemini returned no embedding vectors.")
                vector = list(embeddings[0].values)
            except (
                EmbeddingUnavailableError,
                AIProviderUnavailableError,
                AIQuotaExceededError,
                AIRateLimitError,
                AIUsageStoreUnavailableError,
                AIUsageIdentityError,
            ):
                raise
            except Exception as exc:
                logger.warning(
                    "Gemini embedding request failed: model=%s exc=%s",
                    self._model_id,
                    type(exc).__name__,
                )
                raise EmbeddingUnavailableError(
                    f"Gemini embedding service is unavailable: {type(exc).__name__}"
                ) from exc

        if len(vector) != self._dimensions:
            raise KnowledgeDimensionError(
                f"Embedding dimension mismatch: expected {self._dimensions}, got {len(vector)}."
            )

        self._store.set_cached_embedding(key, self._model_id, vector)
        return [float(x) for x in vector]

    def ingest_pdf(
        self,
        pdf_path: str | Path,
        metadata: DocumentMetadata,
        *,
        max_chars: int = 1200,
        overlap_chars: int = 150,
    ) -> int:
        """Extract pages from a datasheet PDF, chunk with metadata, embed, and store."""
        if metadata.source_type != KnowledgeSourceType.PDF:
            raise ValueError("PDF ingestion requires source_type='pdf'.")

        pages = extract_pdf_pages(pdf_path)
        chunks: list[KnowledgeChunk] = []
        for page_num, page_text in pages:
            page_chunks = chunk_text_with_headings(
                page_text,
                max_chars=max_chars,
                overlap_chars=overlap_chars,
            )
            for idx, (section, chunk_text) in enumerate(page_chunks):
                vec = self.embed_text(chunk_text)
                chunks.append(
                    KnowledgeChunk(
                        chunk_id=f"{metadata.doc_id}__p{page_num}__c{idx}",
                        doc_id=metadata.doc_id,
                        content=chunk_text,
                        source_type=KnowledgeSourceType.PDF,
                        page_number=page_num,
                        section=section,
                        chunk_index=idx,
                        metadata=metadata,
                        embedding=vec,
                    )
                )

        return self._store.upsert_chunks(chunks)

    def _ne555_reference_metadata_and_entries(
        self,
    ) -> tuple[DocumentMetadata, list[tuple[str, str, str]]]:
        metadata = DocumentMetadata(
            doc_id="ne555_slfs022k_ref",
            title=NE555_DATASHEET_REF.title,
            manufacturer=NE555_DATASHEET_REF.manufacturer,
            document_number=NE555_DATASHEET_REF.document_number,
            revision=NE555_DATASHEET_REF.revision,
            component_family="NE555",
            source_type=KnowledgeSourceType.STRUCTURED_REFERENCE,
        )

        entries: list[tuple[str, str, str]] = []
        for pin_num, pin in sorted(NE555_PINS.items()):
            extra = ""
            if pin_num == 4:
                extra = (
                    " In astable operation, Pin 4 (RESET) must be tied to VCC so the timer "
                    "stays enabled; expected DC voltage at Pin 4 is equal to VCC."
                )
            elif pin_num == 8:
                extra = (
                    f" Recommended operating supply VCC is {NE555_LIMITS.vcc_min_v} V to "
                    f"{NE555_LIMITS.vcc_max_v} V."
                )
            entries.append(
                (
                    f"pin_{pin_num}",
                    f"Pin {pin_num} ({pin.name}) — {pin.pin_type}",
                    f"NE555 Pin {pin_num} ({pin.name}, {pin.pin_type}): {pin.description}{extra}",
                )
            )

        entries.append(
            (
                "electrical_limits",
                "NE555 Electrical Limits and Variant Scope",
                (
                    f"{NE555_LIMITS.vcc_range_note} "
                    f"Maximum output current: {NE555_LIMITS.output_max_current_ma} mA. "
                    f"Comparator thresholds: TRIG at 1/3 VCC, THRES at 2/3 VCC. "
                    f"{NE555_LIMITS.variant_warning} "
                    f"Reference: {NE555_DATASHEET_REF.page_note}"
                ),
            )
        )

        entries.append(
            (
                "astable_timing_formulas",
                "Section 6.3.2 Astable Operation Timing Formulas",
                (
                    "NE555 astable timing formulas (TI SLFS022K Section 6.3.2, Figure 6-5): "
                    "High time t_H = 0.693 * (R1 + R2) * C1; "
                    "Low time t_L = 0.693 * R2 * C1; "
                    "Period T = t_H + t_L = 0.693 * (R1 + 2 * R2) * C1; "
                    "Astable oscillation frequency f = 1 / T = 1.44 / ((R1 + 2 * R2) * C1); "
                    "Output waveform duty cycle = t_H / T = (R1 + R2) / (R1 + 2 * R2). "
                    "Pin 2 (TRIG) is tied to Pin 6 (THRES), R1 connects VCC to Pin 7 (DISCH), "
                    "R2 connects Pin 7 to Pin 2/Pin 6, C1 connects Pin 2/Pin 6 to GND, and "
                    "Pin 5 (CONT) is bypassed to GND via 10 nF capacitor C2."
                ),
            )
        )
        return metadata, entries

    def ingest_ne555_reference_pack(self) -> int:
        """Index the authoritative NE555 TI SLFS022K Python reference pack as structured_reference chunks."""
        metadata, entries = self._ne555_reference_metadata_and_entries()

        chunks: list[KnowledgeChunk] = []
        for idx, (slug, section, content) in enumerate(entries):
            vec = self.embed_text(content)
            chunks.append(
                KnowledgeChunk(
                    chunk_id=f"{metadata.doc_id}__{slug}",
                    doc_id=metadata.doc_id,
                    content=content,
                    source_type=KnowledgeSourceType.STRUCTURED_REFERENCE,
                    page_number=None,
                    section=section,
                    chunk_index=idx,
                    metadata=metadata,
                    embedding=vec,
                )
            )

        return self._store.upsert_chunks(chunks)

    def ensure_ne555_reference_pack_initialized(
        self,
        *,
        system_actor_id: str = "system:knowledge_init",
        lock_timeout_seconds: float = 15.0,
    ) -> dict[str, Any]:
        """Idempotently initialize the NE555 reference pack under a bounded lock."""
        metadata, entries = self._ne555_reference_metadata_and_entries()
        expected_ids = [f"{metadata.doc_id}__{slug}" for slug, _, _ in entries]
        try:
            existing_ids = self._store.get_existing_chunk_ids(expected_ids)
        except Exception as exc:
            logger.warning(
                "Knowledge store readiness check failed: exc=%s",
                type(exc).__name__,
            )
            return {
                "ready": False,
                "ingested": 0,
                "skipped_existing": 0,
                "failed": len(expected_ids),
                "total_chunks": 0,
                "reason": type(exc).__name__,
            }

        missing_entries = [
            (idx, slug, section, content)
            for idx, (slug, section, content) in enumerate(entries)
            if f"{metadata.doc_id}__{slug}" not in existing_ids
        ]
        if not missing_entries:
            return {
                "ready": True,
                "ingested": 0,
                "skipped_existing": len(existing_ids),
                "failed": 0,
                "total_chunks": self._store.count_chunks(),
                "reason": "already_initialized",
            }

        if self._embed_fn is None and not (self._settings.gemini_api_key or "").strip():
            logger.info(
                "Skipping NE555 knowledge initialization because GEMINI_API_KEY is not configured."
            )
            return {
                "ready": False,
                "ingested": 0,
                "skipped_existing": len(existing_ids),
                "failed": len(missing_entries),
                "total_chunks": self._store.count_chunks(),
                "reason": "missing_gemini_api_key",
            }

        try:
            with self._store.initialization_lock(
                metadata.doc_id,
                timeout_seconds=lock_timeout_seconds,
                sleep_fn=self._sleep_fn,
            ):
                # Recheck after acquiring lock in case another instance finished first.
                existing_ids = self._store.get_existing_chunk_ids(expected_ids)
                missing_entries = [
                    (idx, slug, section, content)
                    for idx, (slug, section, content) in enumerate(entries)
                    if f"{metadata.doc_id}__{slug}" not in existing_ids
                ]
                if not missing_entries:
                    return {
                        "ready": True,
                        "ingested": 0,
                        "skipped_existing": len(existing_ids),
                        "failed": 0,
                        "total_chunks": self._store.count_chunks(),
                        "reason": "already_initialized",
                    }

                ingested = 0
                try:
                    with scoped_usage_user(system_actor_id):
                        for idx, slug, section, content in missing_entries:
                            vec = self.embed_text(content)
                            chunk = KnowledgeChunk(
                                chunk_id=f"{metadata.doc_id}__{slug}",
                                doc_id=metadata.doc_id,
                                content=content,
                                source_type=KnowledgeSourceType.STRUCTURED_REFERENCE,
                                page_number=None,
                                section=section,
                                chunk_index=idx,
                                metadata=metadata,
                                embedding=vec,
                            )
                            self._store.upsert_chunks([chunk])
                            ingested += 1
                    total = self._store.count_chunks()
                    return {
                        "ready": total > 0,
                        "ingested": ingested,
                        "skipped_existing": len(existing_ids),
                        "failed": 0,
                        "total_chunks": total,
                        "reason": "initialized",
                    }
                except (
                    EmbeddingUnavailableError,
                    AIProviderUnavailableError,
                    AIQuotaExceededError,
                    AIRateLimitError,
                    AIUsageStoreUnavailableError,
                    AIUsageIdentityError,
                    KnowledgeDimensionError,
                ) as exc:
                    logger.warning(
                        "NE555 knowledge initialization deferred safely: exc=%s ingested=%s",
                        type(exc).__name__,
                        ingested,
                    )
                    total = self._store.count_chunks()
                    return {
                        "ready": False,
                        "ingested": ingested,
                        "skipped_existing": len(existing_ids),
                        "failed": len(missing_entries) - ingested,
                        "total_chunks": total,
                        "reason": type(exc).__name__,
                    }
        except (KnowledgeLockTimeoutError, KnowledgeStoreError) as exc:
            # Handled outside the lock context so any failed DB transaction has
            # already rolled back and released its advisory lock before querying again.
            logger.warning(
                "NE555 knowledge initialization store/lock failure: exc=%s",
                type(exc).__name__,
            )
            try:
                total = self._store.count_chunks()
            except KnowledgeStoreError:
                total = 0
            return {
                "ready": total > 0 and isinstance(exc, KnowledgeLockTimeoutError),
                "ingested": 0,
                "skipped_existing": len(existing_ids),
                "failed": len(missing_entries),
                "total_chunks": total,
                "reason": type(exc).__name__,
            }

    def get_readiness_status(self) -> dict[str, Any]:
        """Return a non-sensitive knowledge store readiness summary."""
        backend = "postgres" if isinstance(self._store, PostgresKnowledgeStore) else "sqlite"
        try:
            count = self._store.count_chunks()
            return {
                "ready": count > 0,
                "chunk_count": count,
                "store_backend": backend,
            }
        except Exception as exc:
            return {
                "ready": False,
                "chunk_count": 0,
                "store_backend": backend,
                "reason": type(exc).__name__,
            }

    def retrieve(
        self,
        query: str,
        *,
        top_k: int = 4,
        component_family: Optional[str] = None,
    ) -> list[RetrievedChunk]:
        """Embed a query and retrieve the top-k matching chunks with source citations."""
        clean = query.strip()
        if not clean:
            raise ValueError("Retrieval query cannot be empty.")

        if self._store.count_chunks() == 0:
            return []

        query_vec = self.embed_text(clean)
        return self._store.search(
            query_vec,
            top_k=top_k,
            component_family=component_family,
        )
