"""Unit tests for Pydantic request, response, and envelope contracts."""

import pytest
from pydantic import ValidationError

from app.schemas.common import APIResponse, ErrorDetail
from app.schemas.document import (
    DocumentExtractRequest,
    DownstreamDocumentExtractResponse,
)


def test_valid_document_extract_request(synthetic_extract_payload) -> None:
    """Valid synthetic document extraction payload passes validation."""
    model = DocumentExtractRequest.model_validate(synthetic_extract_payload)
    assert model.document_id == "syn_doc_001"
    assert model.document_type == "synthetic_statement"
    assert model.filename == "synthetic_statement_001.txt"


@pytest.mark.parametrize(
    "overrides",
    [
        {"document_type": "real_bank_statement"},
        {"filename": "../escape.txt"},
        {"filename": "payload.exe"},
        {"content_type": "application/octet-stream"},
        {"content": "   \n\t  "},
        {"content": "x" * 50_001},
        {"unknown_field": "unexpected"},
    ],
)
def test_invalid_document_extract_request_rejected(
    synthetic_extract_payload,
    overrides: dict[str, object],
) -> None:
    """Invalid document types, unsafe filenames, oversized content, and unknown fields fail."""
    bad_payload = dict(synthetic_extract_payload)
    bad_payload.update(overrides)
    with pytest.raises(ValidationError):
        DocumentExtractRequest.model_validate(bad_payload)


def test_downstream_confidence_bounds_enforced() -> None:
    """Confidence scores outside [0.0, 1.0] must fail contract validation."""
    with pytest.raises(ValidationError):
        DownstreamDocumentExtractResponse(
            request_id="req_123",
            service="document-intelligence-mock",
            status="success",
            mode="mock",
            synthetic=True,
            document_id="syn_doc_001",
            document_type="synthetic_statement",
            extracted_fields={"applicant_alias": "Synthetic A"},
            confidence_scores={"applicant_alias": 1.25},
        )


def test_common_api_response_envelope_structure() -> None:
    """Common APIResponse supports both success and error envelopes."""
    success_env = APIResponse[dict[str, str]](
        request_id="req_01",
        service="document-intelligence",
        api_version="v1",
        status="success",
        data={"document_type": "synthetic_statement"},
        errors=[],
        metadata={"duration_ms": 12.5, "mode": "mock"},
    )
    error_env = APIResponse[None](
        request_id="req_01",
        service="document-intelligence",
        api_version="v1",
        status="error",
        data=None,
        errors=[ErrorDetail(code="SERVICE_TIMEOUT", message="Downstream service timed out")],
        metadata={"retryable": True},
    )

    assert success_env.status == "success"
    assert success_env.errors == []
    assert error_env.status == "error"
    assert error_env.data is None
    assert error_env.errors[0].code == "SERVICE_TIMEOUT"
