"""Agentic Workflow route (v1)."""

from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from app.adapters.agentic_workflow import AgenticWorkflowAdapter
from app.api.v1.deps import get_agentic_workflow_adapter
from app.api.v1.execution import execute_persisted_service_call
from app.core.auth import require_operator_or_admin
from app.core.config import Settings, get_settings
from app.db.models import User
from app.db.session import get_db
from app.observability.request_id import get_request_id
from app.schemas.common import APIResponse
from app.schemas.workflow import WorkflowCaseData, WorkflowCaseRequest

router = APIRouter(prefix="/workflows", tags=["workflows"])


@router.post("/cases", response_model=APIResponse[WorkflowCaseData])
async def create_workflow_case(
    payload: WorkflowCaseRequest,
    request: Request,
    settings: Settings = Depends(get_settings),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_operator_or_admin),
    adapter: AgenticWorkflowAdapter = Depends(get_agentic_workflow_adapter),
) -> APIResponse[WorkflowCaseData]:
    """Route a bounded synthetic case workflow request to Project 4 adapter."""
    request_id = getattr(request.state, "request_id", "") or get_request_id()
    workflow_data, duration_ms, run_id = await execute_persisted_service_call(
        db=db,
        request_id=request_id,
        service_name="agentic-workflow",
        step_name="create_bounded_case",
        invoke_fn=lambda: adapter.create_case(payload, request_id),
        summary_fn=lambda res: (
            f"workflow_case_id={res.workflow_case_id} status={res.execution_status} "
            f"review_required={res.human_review_required} mode={res.service_mode}"
        ),
        actor_id=current_user.id,
        lifecycle_manager=getattr(request.app.state, "lifecycle_manager", None),
    )

    return APIResponse[WorkflowCaseData](
        request_id=request_id,
        service="agentic-workflow",
        api_version=settings.api_version,
        status="success",
        data=workflow_data,
        errors=[],
        metadata={
            "run_id": run_id,
            "duration_ms": duration_ms,
            "mode": workflow_data.service_mode,
            "synthetic": workflow_data.synthetic_data,
            "bounded": True,
        },
    )
