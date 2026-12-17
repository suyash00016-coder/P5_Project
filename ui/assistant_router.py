"""Deterministic routing helpers for the Phase 7 FinAI Assistant view."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal
from uuid import uuid4

from ui.client import APIResult, FinAIPlatformClient

AssistantOperation = Literal[
    "document_extraction",
    "risk_evaluation",
    "agentic_workflow",
    "voice_assistance",
]

OPERATION_LABELS: dict[AssistantOperation, str] = {
    "document_extraction": "Document Extraction (Project 1)",
    "risk_evaluation": "Credit Risk Evaluation (Project 2)",
    "agentic_workflow": "Agentic Workflow Case (Project 4)",
    "voice_assistance": "Voice Assistance (Project 3)",
}


@dataclass(frozen=True)
class AssistantExecutionRecord:
    """Structured turn output rendered in the AI Assistant conversation log."""

    user_request: str
    selected_operation: str
    status: Literal["success", "error", "rejected"]
    request_id: str
    result_data: dict[str, Any] | None = None
    warnings: list[str] | None = None
    error_message: str | None = None
    error_code: str | None = None


def dispatch_assistant_operation(
    client: FinAIPlatformClient,
    *,
    token: str,
    operation: str,
    user_request: str,
    params: dict[str, Any],
) -> AssistantExecutionRecord:
    """Deterministically route an explicit assistant operation to Project 5 FastAPI."""
    cleaned_request = (user_request or "").strip()
    if not cleaned_request:
        return AssistantExecutionRecord(
            user_request="",
            selected_operation=operation,
            status="rejected",
            request_id="ui_validation",
            error_code="EMPTY_REQUEST",
            error_message="Please enter a non-empty synthetic request description.",
        )

    if operation == "document_extraction":
        payload = {
            "document_id": params.get("document_id") or f"syn_doc_{uuid4().hex[:8]}",
            "document_type": params.get("document_type", "synthetic_payslip"),
            "filename": params.get("filename", "synthetic_assistant_input.txt"),
            "content_type": "text/plain",
            "content": cleaned_request,
            "metadata": {"source": "streamlit_assistant"},
        }
        api_res: APIResult = client.extract_document(token, payload)
    elif operation == "risk_evaluation":
        payload = {
            "case_id": params.get("case_id") or f"syn_case_{uuid4().hex[:8]}",
            "applicant_alias": params.get("applicant_alias") or "Synthetic Applicant Alpha",
            "monthly_synthetic_income": float(params.get("monthly_synthetic_income", 5000.0)),
            "monthly_synthetic_obligations": float(
                params.get("monthly_synthetic_obligations", 1200.0)
            ),
            "synthetic_credit_utilization": float(params.get("synthetic_credit_utilization", 0.25)),
            "synthetic_history_months": int(params.get("synthetic_history_months", 36)),
            "requested_synthetic_amount": float(params.get("requested_synthetic_amount", 15000.0)),
            "currency": "SYN",
            "metadata": {"source": "streamlit_assistant", "note_ref": "explicit_ui_form"},
        }
        api_res = client.evaluate_risk(token, payload)
    elif operation == "agentic_workflow":
        payload = {
            "case_reference": params.get("case_reference") or "CASE-001",
            "applicant_alias": params.get("applicant_alias") or "Synthetic Applicant Alpha",
            "document_id": params.get("document_id") or f"syn_doc_{uuid4().hex[:8]}",
            "educational_risk_score": float(params.get("educational_risk_score", 25.0)),
            "risk_category": params.get("risk_category", "low"),
            "summary_notes": cleaned_request,
            "require_human_review": bool(params.get("require_human_review", True)),
            "metadata": {"source": "streamlit_assistant"},
        }
        api_res = client.create_agentic_case(token, payload)
    elif operation == "voice_assistance":
        payload = {
            "session_id": params.get("session_id") or f"syn_sess_{uuid4().hex[:8]}",
            "query_text": cleaned_request,
            "language": params.get("language", "en"),
            "channel": "text",
            "metadata": {"source": "streamlit_assistant"},
        }
        api_res = client.assist_voice(token, payload)
    else:
        return AssistantExecutionRecord(
            user_request=cleaned_request,
            selected_operation=operation,
            status="rejected",
            request_id="ui_unsupported_operation",
            error_code="UNSUPPORTED_OPERATION",
            error_message=(
                f"Operation '{operation}' is not supported. Select one of the four supported "
                "deterministic operations."
            ),
        )

    if api_res.ok and isinstance(api_res.data, dict):
        warnings = api_res.data.get("warnings")
        return AssistantExecutionRecord(
            user_request=cleaned_request,
            selected_operation=operation,
            status="success",
            request_id=api_res.request_id,
            result_data=api_res.data,
            warnings=warnings if isinstance(warnings, list) else [],
        )

    return AssistantExecutionRecord(
        user_request=cleaned_request,
        selected_operation=operation,
        status="error",
        request_id=api_res.request_id,
        error_code=api_res.error_code,
        error_message=api_res.error_message,
    )
