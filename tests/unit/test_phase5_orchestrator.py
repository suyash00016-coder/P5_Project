"""Unit tests for Phase 5 workflow definitions, state machine, and cross-service validator."""

import pytest

from pydantic import ValidationError

from app.schemas.document import DocumentExtractData
from app.schemas.orchestrator import WorkflowLaunchRequest, WorkflowReviewRequest
from app.services.orchestrator import (
    InvalidWorkflowTransitionError,
    WORKFLOW_DEFINITIONS,
    WorkflowStateManager,
    WorkflowValidationError,
    WorkflowValidator,
)


def _sample_launch_payload(
    *,
    document_type: str = "synthetic_statement",
    include_voice: bool = False,
) -> WorkflowLaunchRequest:
    data: dict[str, object] = {
        "workflow_type": "synthetic_onboarding_case",
        "case_reference": "syn_unit_case_01",
        "idempotency_key": "idem_unit_01",
        "document": {
            "document_id": "syn_doc_unit_01",
            "document_type": document_type,
            "filename": "statement.txt",
            "content_type": "text/plain",
            "content": "applicant: Synthetic Unit Applicant\nperiod: 2026-06",
            "metadata": {},
        },
        "risk_features": {
            "monthly_synthetic_obligations": 1200.0,
            "synthetic_credit_utilization": 0.25,
            "synthetic_history_months": 36,
            "requested_synthetic_amount": 15000.0,
            "currency": "SYN",
        },
        "summary_notes": "Unit test onboarding workflow",
        "require_human_review": False,
    }
    if include_voice:
        data["voice_query"] = {
            "session_id": "syn_voice_unit_01",
            "query_text": "Status check for synthetic case",
            "language": "en",
            "channel": "text",
        }
    return WorkflowLaunchRequest.model_validate(data)


def test_workflow_definition_is_bounded_and_sequential() -> None:
    """Primary workflow definition defines bounded sequential steps."""
    definition = WORKFLOW_DEFINITIONS["synthetic_onboarding_case"]
    assert len(definition.steps) <= definition.max_steps
    assert [s.service_name for s in definition.steps] == [
        "document-intelligence",
        "risk-ai",
        "agentic-workflow",
        "voice-ai",
    ]
    assert definition.steps[2].retryable_on_transient is False


def test_state_machine_permitted_and_forbidden_transitions() -> None:
    """WorkflowStateManager allows valid transitions and rejects invalid ones."""
    WorkflowStateManager.assert_valid_transition("CREATED", "VALIDATING")
    WorkflowStateManager.assert_valid_transition("VALIDATING", "RUNNING")
    WorkflowStateManager.assert_valid_transition("RUNNING", "WAITING")
    WorkflowStateManager.assert_valid_transition("RUNNING", "COMPLETED")
    WorkflowStateManager.assert_valid_transition("WAITING", "COMPLETED")
    WorkflowStateManager.assert_valid_transition("WAITING", "REJECTED")
    WorkflowStateManager.assert_valid_transition("WAITING", "CANCELLED")

    for terminal in ("COMPLETED", "REJECTED", "FAILED", "CANCELLED"):
        with pytest.raises(InvalidWorkflowTransitionError):
            WorkflowStateManager.assert_valid_transition(terminal, "RUNNING")


def test_review_request_validation() -> None:
    """WorkflowReviewRequest allows APPROVE/REJECT and rejects invalid decisions or blank notes."""
    ok = WorkflowReviewRequest(decision="APPROVE", notes="Verified synthetic case.")
    assert ok.decision == "APPROVE"
    assert ok.notes == "Verified synthetic case."

    with pytest.raises(ValidationError):
        WorkflowReviewRequest(decision="HOLD")  # type: ignore[arg-type]

    with pytest.raises(ValidationError):
        WorkflowReviewRequest(decision="REJECT", notes="   ")

    with pytest.raises(ValidationError):
        WorkflowReviewRequest.model_validate({"decision": "APPROVE", "unknown": True})

    with pytest.raises(InvalidWorkflowTransitionError):
        WorkflowStateManager.assert_valid_transition("CREATED", "COMPLETED")


def test_validator_maps_valid_document_output_and_rejects_missing_income() -> None:
    """Validator maps Document AI output to Risk AI and blocks dependent step on missing fields."""
    payload = _sample_launch_payload(include_voice=True)
    valid_doc = DocumentExtractData(
        document_id="syn_doc_unit_01",
        document_type="synthetic_statement",
        extracted_fields={
            "applicant_alias": "Synthetic Unit Applicant",
            "reported_monthly_inflow": 4500.0,
            "currency": "SYN",
        },
        confidence_scores={"applicant_alias": 0.95},
        synthetic_data=True,
        service_mode="mock",
    )
    risk_req = WorkflowValidator.validate_and_map_risk_input(payload, valid_doc)
    assert risk_req.case_id == "syn_unit_case_01"
    assert risk_req.applicant_alias == "Synthetic Unit Applicant"
    assert risk_req.monthly_synthetic_income == 4500.0

    voice_req = WorkflowValidator.validate_and_map_voice_input(payload)
    assert voice_req is not None
    assert voice_req.case_id == "syn_unit_case_01"

    invalid_doc = DocumentExtractData(
        document_id="syn_doc_unit_01",
        document_type="synthetic_id",
        extracted_fields={"subject_alias": "Synthetic Subject C"},
        confidence_scores={"subject_alias": 0.95},
        synthetic_data=True,
        service_mode="mock",
    )
    with pytest.raises(WorkflowValidationError) as exc_info:
        WorkflowValidator.validate_and_map_risk_input(payload, invalid_doc)
    assert exc_info.value.code == "STEP_INPUT_VALIDATION_FAILED"
