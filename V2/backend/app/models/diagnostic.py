from typing import Optional
from pydantic import BaseModel, Field

from app.models.circuit import ClaimTag
from app.models.hypothesis import HypothesisStatus


class ProposedHypothesis(BaseModel):
    """Structured fault hypothesis proposed by Gemini."""

    hypothesis_id: str = Field(..., min_length=1, max_length=32)
    title: str = Field(..., min_length=1, max_length=160)
    explanation: str = Field(..., min_length=1, max_length=500)
    evidence: str = Field(..., min_length=1, max_length=400)
    claim_tag: ClaimTag
    missing_information: list[str] = Field(default_factory=list)
    initial_status: HypothesisStatus = HypothesisStatus.OPEN
    confidence: float = Field(..., ge=0.0, le=1.0)
    why_investigate: str = Field(..., min_length=1, max_length=300)


class ProposedTestPlan(BaseModel):
    """Structured diagnostic test proposed by Gemini."""

    test_id: str = Field(..., min_length=1, max_length=32)
    objective: str = Field(..., min_length=1, max_length=300)
    instrument: str = Field(..., min_length=1, max_length=128)
    test_point: str = Field(..., min_length=1, max_length=128)
    procedure: list[str] = Field(..., min_length=1)
    expected_result: str = Field(..., min_length=1, max_length=200)
    safety: str = Field(..., min_length=1, max_length=300)
    investigates_hypothesis_ids: list[str] = Field(..., min_length=1)
    reason_for_selection: str = Field(..., min_length=1, max_length=300)
    pin_number: Optional[int] = Field(default=None, ge=1, le=64)
    quantity: Optional[str] = Field(default=None, max_length=32)
    is_repeat: bool = False
    repeat_reason: Optional[str] = Field(default=None, max_length=300)


class InitialDiagnosisResponse(BaseModel):
    """Structured Gemini output after circuit confirmation."""

    hypotheses: list[ProposedHypothesis] = Field(..., min_length=1)
    first_test: ProposedTestPlan
    missing_information: list[str] = Field(default_factory=list)
    diagnostic_notes: str = Field(..., min_length=1, max_length=800)


class FollowUpHypothesisProposal(BaseModel):
    """Structured Gemini proposal to update an existing hypothesis after an observation."""

    hypothesis_id: str = Field(..., min_length=1, max_length=32)
    proposed_status: HypothesisStatus
    evidence: str = Field(..., min_length=1, max_length=400)
    reasoning: str = Field(..., min_length=1, max_length=400)


class FollowUpDiagnosisResponse(BaseModel):
    """Structured Gemini output after a student measurement observation."""

    hypothesis_updates: list[FollowUpHypothesisProposal] = Field(default_factory=list)
    next_test: Optional[ProposedTestPlan] = None
    diagnostic_notes: str = Field(..., min_length=1, max_length=800)
