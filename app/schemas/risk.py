"""Pydantic contracts for Explainable Credit Risk (Project 2) integration."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

RiskCategory = Literal["low", "moderate", "elevated", "high"]


class RiskEvaluateRequest(BaseModel):
    """Validated request containing strictly synthetic features for educational risk scoring."""

    model_config = ConfigDict(extra="forbid")

    case_id: str = Field(
        ...,
        min_length=1,
        max_length=64,
        pattern=r"^[A-Za-z0-9_.-]+$",
        description="Synthetic case identifier.",
    )
    applicant_alias: str = Field(
        ...,
        min_length=1,
        max_length=64,
        description="Synthetic non-PII applicant alias.",
    )
    monthly_synthetic_income: float = Field(
        ...,
        ge=0.0,
        le=1_000_000.0,
        description="Synthetic monthly income figure (SYN units).",
    )
    monthly_synthetic_obligations: float = Field(
        ...,
        ge=0.0,
        le=1_000_000.0,
        description="Synthetic monthly obligations figure (SYN units).",
    )
    synthetic_credit_utilization: float = Field(
        ...,
        ge=0.0,
        le=1.0,
        description="Synthetic utilization ratio between 0.0 and 1.0.",
    )
    synthetic_history_months: int = Field(
        ...,
        ge=0,
        le=600,
        description="Synthetic history length in months.",
    )
    requested_synthetic_amount: float = Field(
        ...,
        gt=0.0,
        le=10_000_000.0,
        description="Synthetic requested amount (SYN units).",
    )
    currency: Literal["SYN"] = Field(
        default="SYN",
        description="Synthetic prototype currency marker.",
    )
    metadata: dict[str, str] = Field(
        default_factory=dict,
        description="Optional non-sensitive synthetic metadata tags.",
    )

    @field_validator("applicant_alias")
    @classmethod
    def validate_non_blank_alias(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("applicant_alias must not be blank")
        return cleaned


class RiskEvaluateData(BaseModel):
    """Normalized educational credit-risk evaluation payload."""

    model_config = ConfigDict(extra="forbid")

    case_id: str = Field(..., min_length=1)
    educational_risk_score: float = Field(..., ge=0.0, le=100.0)
    risk_category: RiskCategory
    explanation: str = Field(..., min_length=1)
    contributing_factors: list[str] = Field(..., min_length=1)
    educational_disclaimer: str = Field(..., min_length=1)
    synthetic_data: Literal[True] = True
    service_mode: Literal["mock", "real"]
