"""Pydantic contracts for bounded cross-service workflow orchestration (Phase 5)."""

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.schemas.document import DocumentExtractRequest
from app.schemas.runs import WorkflowStepOut
from app.schemas.voice import SupportedLanguage, VoiceChannel


class WorkflowRiskFeaturesInput(BaseModel):
    """Validated synthetic credit-risk features complementing Project 1 extraction."""

    model_config = ConfigDict(extra="forbid")

    monthly_synthetic_obligations: float = Field(..., ge=0.0, le=1_000_000.0)
    synthetic_credit_utilization: float = Field(..., ge=0.0, le=1.0)
    synthetic_history_months: int = Field(..., ge=0, le=600)
    requested_synthetic_amount: float = Field(..., gt=0.0, le=10_000_000.0)
    currency: Literal["SYN"] = "SYN"


class WorkflowVoiceQueryInput(BaseModel):
    """Optional explicit multilingual query for Project 3 inside a workflow."""

    model_config = ConfigDict(extra="forbid")

    session_id: str = Field(
        ...,
        min_length=1,
        max_length=64,
        pattern=r"^[A-Za-z0-9_.-]+$",
    )
    query_text: str = Field(..., min_length=1, max_length=2000)
    language: SupportedLanguage = "en"
    channel: VoiceChannel = "text"

    @field_validator("query_text")
    @classmethod
    def validate_non_blank_query(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("query_text must not be blank")
        return cleaned


class WorkflowLaunchRequest(BaseModel):
    """Validated gateway request to launch a bounded cross-service workflow."""

    model_config = ConfigDict(extra="forbid")

    workflow_type: Literal["synthetic_onboarding_case"] = "synthetic_onboarding_case"
    case_reference: str = Field(
        ...,
        min_length=1,
        max_length=64,
        pattern=r"^[A-Za-z0-9_.-]+$",
    )
    idempotency_key: str | None = Field(
        default=None,
        min_length=4,
        max_length=128,
        pattern=r"^[A-Za-z0-9_.:-]+$",
    )
    document: DocumentExtractRequest
    risk_features: WorkflowRiskFeaturesInput
    summary_notes: str = Field(..., min_length=1, max_length=1000)
    require_human_review: bool = True
    voice_query: WorkflowVoiceQueryInput | None = None
    metadata: dict[str, str] = Field(default_factory=dict)

    @field_validator("summary_notes")
    @classmethod
    def validate_non_blank_notes(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("summary_notes must not be blank")
        return cleaned


class WorkflowReviewRequest(BaseModel):
    """Validated human-review decision payload for a WAITING workflow."""

    model_config = ConfigDict(extra="forbid")

    decision: Literal["APPROVE", "REJECT"]
    notes: str | None = Field(default=None, max_length=500)

    @field_validator("notes")
    @classmethod
    def validate_non_blank_notes_when_present(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("notes must not be blank when provided")
        return cleaned


class OrchestratedWorkflowSummary(BaseModel):
    """Summary view of an orchestrated workflow execution."""

    model_config = ConfigDict(from_attributes=True, extra="forbid")

    run_id: str
    request_id: str
    workflow_type: str
    current_state: str
    overall_status: str
    current_step: str | None = None
    idempotency_key: str | None = None
    error_code: str | None = None
    error_message: str | None = None
    reviewed_by: int | None = None
    reviewer_username: str | None = None
    review_decision: Literal["APPROVE", "REJECT"] | None = None
    review_notes: str | None = None
    reviewed_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class OrchestratedWorkflowDetail(OrchestratedWorkflowSummary):
    """Detailed view of an orchestrated workflow including safe consolidated output and steps."""

    steps: list[WorkflowStepOut] = Field(default_factory=list)
    consolidated_output: dict[str, Any] | None = None


class OrchestratedWorkflowListData(BaseModel):
    """Paginated list payload returned by GET /api/v1/orchestrator/workflows."""

    model_config = ConfigDict(extra="forbid")

    workflows: list[OrchestratedWorkflowSummary]
    total: int
    limit: int
    offset: int
