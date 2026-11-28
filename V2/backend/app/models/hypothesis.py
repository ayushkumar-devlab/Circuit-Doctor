from enum import Enum
from pydantic import BaseModel, Field

from app.models.circuit import ClaimTag


class HypothesisStatus(str, Enum):
    """Hypothesis ledger statuses matching DESIGN.md."""

    OPEN = "open"
    SUPPORTED = "supported"
    WEAKENED = "weakened"
    ELIMINATED = "eliminated"


class Hypothesis(BaseModel):
    """A candidate fault hypothesis tracked in the ledger."""

    id: str = Field(..., min_length=1, max_length=32)
    title: str = Field(..., min_length=1, max_length=160)
    evidence_summary: str = Field(..., min_length=1, max_length=500)
    tag: ClaimTag = ClaimTag.ASSUMED
    status: HypothesisStatus = HypothesisStatus.OPEN
    rationale: str = ""


class HypothesisUpdateProposal(BaseModel):
    """AI-proposed hypothesis update; validated deterministically by backend code."""

    hypothesis_id: str = Field(..., min_length=1, max_length=32)
    proposed_status: HypothesisStatus
    reason: str = Field(..., min_length=1, max_length=500)
