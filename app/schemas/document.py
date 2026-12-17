"""Pydantic contracts for Document Intelligence (Project 1) integration."""

from pathlib import PurePosixPath
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

DocumentType = Literal[
    "synthetic_statement",
    "synthetic_invoice",
    "synthetic_payslip",
    "synthetic_id",
]
AllowedContentType = Literal[
    "text/plain",
    "application/json",
    "application/pdf",
    "image/png",
    "image/jpeg",
]
ALLOWED_FILE_EXTENSIONS = {".txt", ".json", ".pdf", ".png", ".jpg", ".jpeg"}


class DocumentExtractRequest(BaseModel):
    """Validated gateway request for synthetic document extraction."""

    model_config = ConfigDict(extra="forbid")

    document_id: str = Field(
        ...,
        min_length=1,
        max_length=64,
        pattern=r"^[A-Za-z0-9_.-]+$",
        description="Synthetic document identifier.",
    )
    document_type: DocumentType = Field(
        ...,
        description="Supported synthetic document category.",
    )
    filename: str = Field(
        ...,
        min_length=1,
        max_length=128,
        description="Synthetic filename (.txt, .json, or .pdf).",
    )
    content_type: AllowedContentType = Field(
        default="text/plain",
        description="MIME content type of the synthetic payload.",
    )
    content: str = Field(
        ...,
        min_length=1,
        max_length=50_000,
        description="Synthetic document text payload (never real customer data).",
    )
    metadata: dict[str, str] = Field(
        default_factory=dict,
        description="Optional non-sensitive synthetic metadata tags.",
    )

    @field_validator("filename")
    @classmethod
    def validate_safe_filename(cls, value: str) -> str:
        """Ensure filename has no path traversal and uses an allowed extension."""
        cleaned = value.strip()
        if "/" in cleaned or "\\" in cleaned or ".." in cleaned:
            raise ValueError("filename must not contain path separators or traversal segments")
        suffix = PurePosixPath(cleaned).suffix.lower()
        if suffix not in ALLOWED_FILE_EXTENSIONS:
            raise ValueError(
                f"filename extension must be one of {sorted(ALLOWED_FILE_EXTENSIONS)}"
            )
        return cleaned

    @field_validator("content")
    @classmethod
    def validate_non_whitespace_content(cls, value: str) -> str:
        """Reject blank whitespace-only document content."""
        if not value.strip():
            raise ValueError("content must not be blank")
        return value


class DocumentExtractData(BaseModel):
    """Normalized extraction payload returned inside the platform response envelope."""

    model_config = ConfigDict(extra="forbid")

    document_id: str
    document_type: str
    extracted_fields: dict[str, Any] = Field(default_factory=dict)
    confidence_scores: dict[str, float] = Field(default_factory=dict)
    warnings: list[str] = Field(default_factory=list)
    synthetic_data: bool = True
    service_mode: Literal["mock", "real"]


class DownstreamDocumentExtractResponse(BaseModel):
    """Contract enforced on responses from the downstream Document AI service."""

    model_config = ConfigDict(extra="ignore")

    request_id: str = Field(..., min_length=1)
    service: str = Field(..., min_length=1)
    status: Literal["success"]
    mode: Literal["mock", "real"]
    synthetic: bool
    document_id: str = Field(..., min_length=1)
    document_type: str = Field(..., min_length=1)
    extracted_fields: dict[str, Any]
    confidence_scores: dict[str, float] = Field(default_factory=dict)
    warnings: list[str] = Field(default_factory=list)

    @field_validator("confidence_scores")
    @classmethod
    def validate_confidence_bounds(cls, scores: dict[str, float]) -> dict[str, float]:
        """Ensure confidence scores are normalized probabilities between 0.0 and 1.0."""
        for field_name, score in scores.items():
            if not 0.0 <= score <= 1.0:
                raise ValueError(
                    f"confidence score for '{field_name}' must be between 0.0 and 1.0"
                )
        return scores


class DownstreamHealthResponse(BaseModel):
    """Contract enforced on downstream Document AI /health responses."""

    model_config = ConfigDict(extra="ignore")

    status: Literal["healthy", "degraded"]
    service: str = Field(..., min_length=1)
    mode: Literal["mock", "real"]
    version: str = Field(default="v1")
