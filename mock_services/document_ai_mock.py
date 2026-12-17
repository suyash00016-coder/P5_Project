"""Standalone mock Document Intelligence (Project 1) service using synthetic data."""

from typing import Any, Literal
from uuid import uuid4

from fastapi import FastAPI, Header, Response
from pydantic import BaseModel, ConfigDict, Field


class MockExtractRequest(BaseModel):
    """Contract-compatible synthetic extraction request accepted by the mock service."""

    model_config = ConfigDict(extra="ignore")

    document_id: str = Field(..., min_length=1, max_length=64)
    document_type: str = Field(..., min_length=1, max_length=64)
    filename: str = Field(..., min_length=1, max_length=128)
    content_type: str = Field(default="text/plain")
    content: str = Field(..., min_length=1, max_length=10_000_000)
    metadata: dict[str, str] = Field(default_factory=dict)


class MockExtractResponse(BaseModel):
    """Explicitly labelled mock extraction response."""

    request_id: str
    service: str = "document-intelligence-mock"
    status: Literal["success"] = "success"
    mode: Literal["mock"] = "mock"
    synthetic: bool = True
    document_id: str
    document_type: str
    extracted_fields: dict[str, Any]
    confidence_scores: dict[str, float]
    warnings: list[str] = Field(default_factory=list)


def _extract_synthetic_fields(document_type: str, content: str) -> dict[str, Any]:
    """Produce deterministic synthetic fields without storing or logging raw content."""
    parsed_kv: dict[str, str] = {}
    if not content.startswith("base64:"):
        for line in content.splitlines():
            if ":" in line:
                key, value = line.split(":", 1)
                cleaned_key = key.strip().lower().replace(" ", "_")
                cleaned_val = value.strip()
                if cleaned_key and cleaned_val:
                    parsed_kv[cleaned_key] = cleaned_val

    defaults_by_type: dict[str, dict[str, Any]] = {
        "synthetic_statement": {
            "applicant_alias": parsed_kv.get("applicant", "Synthetic Applicant A"),
            "statement_period": parsed_kv.get("period", "2026-01"),
            "reported_monthly_inflow": 4500.0,
            "currency": "SYN",
        },
        "synthetic_invoice": {
            "vendor_alias": parsed_kv.get("vendor", "Synthetic Supplier Co"),
            "invoice_reference": parsed_kv.get("invoice", "SYN-INV-001"),
            "total_amount": 1200.0,
            "currency": "SYN",
        },
        "synthetic_payslip": {
            "employee_alias": parsed_kv.get("employee", "Synthetic Worker B"),
            "pay_period": parsed_kv.get("period", "2026-01"),
            "net_synthetic_pay": 3200.0,
            "currency": "SYN",
        },
        "synthetic_id": {
            "subject_alias": parsed_kv.get("subject", "Synthetic Subject C"),
            "synthetic_id_number": parsed_kv.get("id_number", "SYN-ID-0001"),
            "verification_marker": "synthetic_valid",
        },
    }
    return defaults_by_type.get(
        document_type,
        {"summary_label": "synthetic_document", "line_count": len(content.splitlines())},
    )


app = FastAPI(
    title="Mock Document Intelligence Service",
    description="Standalone synthetic Document AI mock service for Project 5 Phase 1.",
    version="v1",
)


@app.get("/health")
async def health(
    response: Response,
    x_request_id: str | None = Header(default=None, alias="X-Request-ID"),
) -> dict[str, str]:
    """Return mock service health status and propagate X-Request-ID."""
    req_id = x_request_id.strip() if x_request_id and x_request_id.strip() else f"mock_{uuid4().hex[:12]}"
    response.headers["X-Request-ID"] = req_id
    return {
        "status": "healthy",
        "service": "document-intelligence-mock",
        "mode": "mock",
        "version": "v1",
    }


@app.post("/api/v1/extract", response_model=MockExtractResponse)
async def extract_document(
    payload: MockExtractRequest,
    response: Response,
    x_request_id: str | None = Header(default=None, alias="X-Request-ID"),
) -> MockExtractResponse:
    """Return deterministic synthetic extracted fields labeled as mock output."""
    req_id = x_request_id.strip() if x_request_id and x_request_id.strip() else f"mock_{uuid4().hex[:12]}"
    response.headers["X-Request-ID"] = req_id

    fields = _extract_synthetic_fields(payload.document_type, payload.content)
    confidences = {field_name: 0.95 for field_name in fields}

    return MockExtractResponse(
        request_id=req_id,
        document_id=payload.document_id,
        document_type=payload.document_type,
        extracted_fields=fields,
        confidence_scores=confidences,
        warnings=["MOCK_SERVICE_OUTPUT: synthetic data for educational prototype only"],
    )
