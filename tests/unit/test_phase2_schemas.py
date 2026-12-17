"""Unit tests for Phase 2 Pydantic contracts (Risk, Voice, and Agentic Workflow)."""

import pytest
from pydantic import ValidationError

from app.schemas.risk import RiskEvaluateData, RiskEvaluateRequest
from app.schemas.voice import VoiceAssistData, VoiceAssistRequest
from app.schemas.workflow import WorkflowCaseData, WorkflowCaseRequest


@pytest.mark.parametrize(
    "overrides",
    [
        {"case_id": ""},
        {"monthly_synthetic_income": -10.0},
        {"synthetic_credit_utilization": 1.5},
        {"currency": "USD"},
        {"unknown_field": "unexpected"},
    ],
)
def test_invalid_risk_evaluate_request_rejected(
    synthetic_risk_payload,
    overrides: dict[str, object],
) -> None:
    """Invalid features, non-SYN currency, and unknown fields are rejected."""
    bad = dict(synthetic_risk_payload)
    bad.update(overrides)
    with pytest.raises(ValidationError):
        RiskEvaluateRequest.model_validate(bad)


@pytest.mark.parametrize(
    "overrides",
    [
        {"query_text": "   "},
        {"language": "fr"},
        {"channel": "video"},
        {"session_id": "bad session!"},
        {"unknown_field": 123},
    ],
)
def test_invalid_voice_assist_request_rejected(
    synthetic_voice_payload,
    overrides: dict[str, object],
) -> None:
    """Unsupported language, blank text, invalid channel, and unknown fields fail."""
    bad = dict(synthetic_voice_payload)
    bad.update(overrides)
    with pytest.raises(ValidationError):
        VoiceAssistRequest.model_validate(bad)


@pytest.mark.parametrize(
    "overrides",
    [
        {"educational_risk_score": 105.0},
        {"risk_category": "approved"},
        {"summary_notes": "  "},
        {"applicant_alias": ""},
        {"unknown_field": True},
    ],
)
def test_invalid_workflow_case_request_rejected(
    synthetic_workflow_payload,
    overrides: dict[str, object],
) -> None:
    """Out-of-bounds risk score, invalid category, blank notes, and unknown fields fail."""
    bad = dict(synthetic_workflow_payload)
    bad.update(overrides)
    with pytest.raises(ValidationError):
        WorkflowCaseRequest.model_validate(bad)


def test_phase2_response_contracts_reject_unknown_or_missing_fields() -> None:
    """Response data schemas reject missing required fields and unknown extra fields."""
    with pytest.raises(ValidationError):
        RiskEvaluateData.model_validate(
            {
                "case_id": "c1",
                "educational_risk_score": 40.0,
                "risk_category": "moderate",
                "explanation": "ok",
                "contributing_factors": ["f1"],
                "educational_disclaimer": "edu",
                "synthetic_data": True,
                "service_mode": "mock",
                "extra_unexpected": "nope",
            }
        )

    with pytest.raises(ValidationError):
        VoiceAssistData.model_validate(
            {
                "session_id": "s1",
                "language": "en",
                "channel": "text",
                "intent_detected": "faq",
                "synthetic_data": True,
                "service_mode": "mock",
                # missing response_text
            }
        )

    with pytest.raises(ValidationError):
        WorkflowCaseData.model_validate(
            {
                "workflow_case_id": "wf_1",
                "case_reference": "c1",
                "execution_status": "REVIEW_PENDING",
                "human_review_required": True,
                "checkpoint_reason": "policy",
                "steps_executed": [],  # min_length=1 violated
                "synthetic_data": True,
                "service_mode": "mock",
            }
        )
