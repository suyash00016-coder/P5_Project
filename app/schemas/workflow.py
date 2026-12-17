"""Pydantic contracts for Agentic Workflow (Project 4) integration."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.schemas.risk import RiskCategory

WorkflowExecutionStatus = Literal["REVIEW_PENDING", "COMPLETED", "NEEDS_ATTENTION"]


class WorkflowCaseRequest(BaseModel):
    """Validated bounded workflow case submission request."""

    model_config = ConfigDict(extra="forbid")

    case_reference: str = Field(
        ...,
        min_length=1,
        max_length=64,
        pattern=r"^[A-Za-z0-9_.-]+$",
        description="Synthetic case reference identifier.",
    )
    applicant_alias: str = Field(
        ...,
        min_length=1,
        max_length=64,
        description="Synthetic applicant alias.",
    )
    document_id: str = Field(
        ...,
        min_length=1,
        max_length=64,
        pattern=r"^[A-Za-z0-9_.-]+$",
        description="Synthetic document identifier linked to this case.",
    )
    educational_risk_score: float = Field(
        ...,
        ge=0.0,
        le=100.0,
        description="Educational synthetic risk score from Project 2.",
    )
    risk_category: RiskCategory = Field(
        ...,
        description="Educational synthetic risk category.",
    )
    summary_notes: str = Field(
        ...,
        min_length=1,
        max_length=1000,
        description="Bounded synthetic case summary notes.",
    )
    require_human_review: bool = Field(
        default=True,
        description="Whether to pause at a human-review checkpoint.",
    )
    metadata: dict[str, str] = Field(
        default_factory=dict,
        description="Optional non-sensitive metadata tags.",
    )

    @field_validator("applicant_alias", "summary_notes")
    @classmethod
    def validate_non_blank_strings(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("field must not be blank")
        return cleaned


class WorkflowCaseData(BaseModel):
    """Normalized bounded workflow execution payload."""

    model_config = ConfigDict(extra="forbid")

    workflow_case_id: str = Field(..., min_length=1)
    case_reference: str = Field(..., min_length=1)
    execution_status: WorkflowExecutionStatus
    human_review_required: bool
    checkpoint_reason: str = Field(..., min_length=1)
    steps_executed: list[str] = Field(..., min_length=1)
    warnings: list[str] = Field(default_factory=list)
    synthetic_data: Literal[True] = True
    service_mode: Literal["mock", "real"]
