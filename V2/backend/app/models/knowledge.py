from enum import Enum
from typing import Any, Optional
from pydantic import BaseModel, Field


class KnowledgeSourceType(str, Enum):
    """Distinguishes extracted PDF datasheet pages from Python reference packs."""

    PDF = "pdf"
    STRUCTURED_REFERENCE = "structured_reference"


class DocumentMetadata(BaseModel):
    """Provenance metadata for an ingested datasheet or reference pack."""

    doc_id: str = Field(..., min_length=1, max_length=128)
    title: str = Field(..., min_length=1, max_length=300)
    manufacturer: Optional[str] = Field(default=None, max_length=150)
    document_number: Optional[str] = Field(default=None, max_length=64)
    revision: Optional[str] = Field(default=None, max_length=64)
    component_family: Optional[str] = Field(default=None, max_length=64)
    source_type: KnowledgeSourceType
    source_path: Optional[str] = Field(default=None, max_length=500)


class KnowledgeChunk(BaseModel):
    """A single indexed text chunk with provenance and embedding vector."""

    chunk_id: str = Field(..., min_length=1, max_length=160)
    doc_id: str = Field(..., min_length=1, max_length=128)
    content: str = Field(..., min_length=1)
    source_type: KnowledgeSourceType
    page_number: Optional[int] = Field(default=None, ge=1)
    section: Optional[str] = Field(default=None, max_length=200)
    chunk_index: int = Field(default=0, ge=0)
    metadata: DocumentMetadata
    embedding: list[float] = Field(..., min_length=1)


class Citation(BaseModel):
    """Source citation returned alongside a retrieved chunk."""

    source_type: KnowledgeSourceType
    doc_id: str
    title: str
    manufacturer: Optional[str] = None
    document_number: Optional[str] = None
    revision: Optional[str] = None
    page_number: Optional[int] = None
    section: Optional[str] = None
    label: str


class RetrievedChunk(BaseModel):
    """Semantic search result with cosine similarity score and source citation."""

    chunk_id: str
    content: str
    score: float
    citation: Citation


class AgentToolCallRecord(BaseModel):
    """Audit record of a single validated, read-only agent tool execution."""

    tool_name: str
    arguments: dict[str, Any] = Field(default_factory=dict)
    succeeded: bool = True
    error: Optional[str] = None


class AgentDiagnosisResult(BaseModel):
    """Structured response from the controlled CircuitDiagnosisAgent."""

    answer: str
    citations: list[Citation] = Field(default_factory=list)
    tool_calls: list[AgentToolCallRecord] = Field(default_factory=list)
    round_trips: int = Field(default=0, ge=0)
    needs_clarification: bool = False
    fallback_used: bool = False
    unavailable_reason: Optional[str] = None
