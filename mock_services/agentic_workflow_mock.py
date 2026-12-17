"""Standalone mock Agentic Workflow (Project 4) service for bounded case execution."""

from uuid import uuid4

from fastapi import FastAPI, Header, Response

from app.schemas.common import APIResponse
from app.schemas.workflow import (
    WorkflowCaseData,
    WorkflowCaseRequest,
    WorkflowExecutionStatus,
)

app = FastAPI(
    title="Mock Agentic Workflow Service",
    description="Standalone bounded synthetic Agentic Workflow mock service for Project 5.",
    version="v1",
)


def _resolve_mock_request_id(header_value: str | None) -> str:
    if header_value and header_value.strip():
        return header_value.strip()
    return f"mock_wf_{uuid4().hex[:12]}"


@app.get("/health")
async def health(
    response: Response,
    x_request_id: str | None = Header(default=None, alias="X-Request-ID"),
) -> dict[str, str]:
    """Return mock Agentic Workflow health status and echo X-Request-ID."""
    req_id = _resolve_mock_request_id(x_request_id)
    response.headers["X-Request-ID"] = req_id
    return {
        "status": "healthy",
        "service": "agentic-workflow-mock",
        "mode": "mock",
        "version": "v1",
    }


@app.post("/api/v1/cases", response_model=APIResponse[WorkflowCaseData])
async def create_workflow_case(
    payload: WorkflowCaseRequest,
    response: Response,
    x_request_id: str | None = Header(default=None, alias="X-Request-ID"),
) -> APIResponse[WorkflowCaseData]:
    """Execute bounded deterministic steps and pause at REVIEW_PENDING when required."""
    req_id = _resolve_mock_request_id(x_request_id)
    response.headers["X-Request-ID"] = req_id

    human_review = payload.require_human_review or payload.risk_category in {"elevated", "high"}
    status: WorkflowExecutionStatus = "REVIEW_PENDING" if human_review else "COMPLETED"
    checkpoint_reason = (
        f"Paused at bounded human-review checkpoint (risk_category={payload.risk_category})."
        if human_review
        else "Bounded synthetic checks completed without manual hold."
    )

    data = WorkflowCaseData(
        workflow_case_id=f"wf_case_{payload.case_reference}",
        case_reference=payload.case_reference,
        execution_status=status,
        human_review_required=human_review,
        checkpoint_reason=checkpoint_reason,
        steps_executed=[
            "validate_synthetic_case_inputs",
            "verify_linked_document_reference",
            "evaluate_bounded_policy_checkpoint",
        ],
        warnings=["MOCK_SERVICE_OUTPUT: bounded synthetic workflow simulation"],
        synthetic_data=True,
        service_mode="mock",
    )

    return APIResponse[WorkflowCaseData](
        request_id=req_id,
        service="agentic-workflow-mock",
        api_version="v1",
        status="success",
        data=data,
        errors=[],
        metadata={
            "mode": "mock",
            "synthetic": True,
            "bounded": True,
        },
    )
