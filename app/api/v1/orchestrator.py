"""Bounded cross-service workflow orchestrator API endpoints (v1)."""

import time
from typing import Any

from fastapi import APIRouter, Depends, Query, Request, status
from sqlalchemy.orm import Session

from app.api.v1.deps import (
    build_adapter_from_record,
    get_agentic_workflow_adapter,
    get_document_ai_adapter,
    get_risk_ai_adapter,
    get_voice_ai_adapter,
)
from app.core.auth import require_any_authenticated, require_operator_or_admin
from app.core.config import Settings, get_settings
from app.db.models import User, WorkflowRun
from app.db.session import get_db
from app.observability.request_id import get_request_id
from app.schemas.common import APIResponse
from app.schemas.orchestrator import (
    OrchestratedWorkflowDetail,
    OrchestratedWorkflowListData,
    OrchestratedWorkflowSummary,
    WorkflowLaunchRequest,
    WorkflowReviewRequest,
)
from app.schemas.runs import WorkflowStepOut
from app.services.orchestrator import WorkflowEngine
from app.services.registry import list_services

router = APIRouter(prefix="/orchestrator/workflows", tags=["orchestrator"])


def _resolve_adapters(
    request: Request,
    settings: Settings,
    db: Session,
) -> dict[str, Any]:
    overrides = request.app.dependency_overrides
    registry_map = {item.service_name: item for item in list_services(db)}

    provider_map = {
        "document-intelligence": get_document_ai_adapter,
        "risk-ai": get_risk_ai_adapter,
        "voice-ai": get_voice_ai_adapter,
        "agentic-workflow": get_agentic_workflow_adapter,
    }

    adapters: dict[str, Any] = {}
    for service_name, provider in provider_map.items():
        override_fn = overrides.get(provider)
        if override_fn is not None:
            adapters[service_name] = override_fn()
        elif service_name in registry_map:
            adapters[service_name] = build_adapter_from_record(
                registry_map[service_name], settings
            )
    return adapters


def _to_workflow_detail(
    run: WorkflowRun,
    consolidated_output: dict[str, Any] | None,
) -> OrchestratedWorkflowDetail:
    summary = OrchestratedWorkflowSummary.model_validate(run)
    return OrchestratedWorkflowDetail(
        **summary.model_dump(),
        steps=[WorkflowStepOut.model_validate(step) for step in run.steps],
        consolidated_output=consolidated_output,
    )


@router.post(
    "",
    response_model=APIResponse[OrchestratedWorkflowDetail],
    status_code=status.HTTP_201_CREATED,
)
async def launch_workflow(
    payload: WorkflowLaunchRequest,
    request: Request,
    settings: Settings = Depends(get_settings),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_operator_or_admin),
) -> APIResponse[OrchestratedWorkflowDetail]:
    """Validate and sequentially execute a bounded cross-service workflow."""
    start = time.perf_counter()
    request_id = getattr(request.state, "request_id", "") or get_request_id()
    lifecycle_manager = getattr(request.app.state, "lifecycle_manager", None)
    if lifecycle_manager is not None:
        await lifecycle_manager.ensure_services_for_workflow(
            db,
            payload.workflow_type,
            has_voice_query=payload.voice_query is not None,
            request_id=request_id,
            actor_id=current_user.id,
        )
    adapters = _resolve_adapters(request, settings, db)

    engine = WorkflowEngine(settings)
    result = await engine.execute(
        db,
        payload=payload,
        request_id=request_id,
        actor_id=current_user.id,
        adapters=adapters,
    )
    run = engine.get_workflow(db, result.run_id)
    detail = _to_workflow_detail(run, result.consolidated_output)
    duration_ms = round((time.perf_counter() - start) * 1000.0, 2)

    return APIResponse[OrchestratedWorkflowDetail](
        request_id=request_id,
        service="platform-orchestrator",
        api_version=settings.api_version,
        status="success",
        data=detail,
        errors=[],
        metadata={
            "run_id": run.run_id,
            "workflow_type": run.workflow_type,
            "duration_ms": duration_ms,
        },
    )


@router.get("", response_model=APIResponse[OrchestratedWorkflowListData])
async def list_orchestrated_workflows(
    request: Request,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    settings: Settings = Depends(get_settings),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_any_authenticated),
) -> APIResponse[OrchestratedWorkflowListData]:
    """List orchestrated workflow executions (Admin, Operator, Viewer)."""
    start = time.perf_counter()
    request_id = getattr(request.state, "request_id", "") or get_request_id()
    rows, total = WorkflowEngine.list_workflows(db, limit=limit, offset=offset)
    items = [OrchestratedWorkflowSummary.model_validate(item) for item in rows]
    duration_ms = round((time.perf_counter() - start) * 1000.0, 2)

    return APIResponse[OrchestratedWorkflowListData](
        request_id=request_id,
        service="platform-orchestrator",
        api_version=settings.api_version,
        status="success",
        data=OrchestratedWorkflowListData(
            workflows=items,
            total=total,
            limit=limit,
            offset=offset,
        ),
        errors=[],
        metadata={"duration_ms": duration_ms, "source": "postgresql"},
    )


@router.get("/{run_id}", response_model=APIResponse[OrchestratedWorkflowDetail])
async def get_orchestrated_workflow_detail(
    run_id: str,
    request: Request,
    settings: Settings = Depends(get_settings),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_any_authenticated),
) -> APIResponse[OrchestratedWorkflowDetail]:
    """Inspect an orchestrated workflow's state, steps, and consolidated output."""
    start = time.perf_counter()
    request_id = getattr(request.state, "request_id", "") or get_request_id()
    run = WorkflowEngine.get_workflow(db, run_id)
    detail = _to_workflow_detail(run, WorkflowEngine.parse_consolidated_output(run))
    duration_ms = round((time.perf_counter() - start) * 1000.0, 2)

    return APIResponse[OrchestratedWorkflowDetail](
        request_id=request_id,
        service="platform-orchestrator",
        api_version=settings.api_version,
        status="success",
        data=detail,
        errors=[],
        metadata={"duration_ms": duration_ms, "source": "postgresql"},
    )


@router.post("/{run_id}/review", response_model=APIResponse[OrchestratedWorkflowDetail])
async def review_orchestrated_workflow(
    run_id: str,
    payload: WorkflowReviewRequest,
    request: Request,
    settings: Settings = Depends(get_settings),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_operator_or_admin),
) -> APIResponse[OrchestratedWorkflowDetail]:
    """Submit a human-review decision (APPROVE or REJECT) for a WAITING workflow."""
    start = time.perf_counter()
    request_id = getattr(request.state, "request_id", "") or get_request_id()
    engine = WorkflowEngine(settings)
    updated = engine.review_workflow(
        db,
        run_id=run_id,
        payload=payload,
        reviewer=current_user,
        request_id=request_id,
    )
    detail = _to_workflow_detail(updated, WorkflowEngine.parse_consolidated_output(updated))
    duration_ms = round((time.perf_counter() - start) * 1000.0, 2)

    return APIResponse[OrchestratedWorkflowDetail](
        request_id=request_id,
        service="platform-orchestrator",
        api_version=settings.api_version,
        status="success",
        data=detail,
        errors=[],
        metadata={
            "duration_ms": duration_ms,
            "run_id": updated.run_id,
            "review_decision": updated.review_decision,
        },
    )


@router.post("/{run_id}/cancel", response_model=APIResponse[OrchestratedWorkflowSummary])
async def cancel_orchestrated_workflow(
    run_id: str,
    request: Request,
    settings: Settings = Depends(get_settings),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_operator_or_admin),
) -> APIResponse[OrchestratedWorkflowSummary]:
    """Safely cancel a non-terminal workflow run (Operator or Admin only)."""
    start = time.perf_counter()
    request_id = getattr(request.state, "request_id", "") or get_request_id()
    engine = WorkflowEngine(settings)
    updated = engine.cancel_workflow(
        db,
        run_id=run_id,
        actor_id=current_user.id,
        request_id=request_id,
    )
    duration_ms = round((time.perf_counter() - start) * 1000.0, 2)

    return APIResponse[OrchestratedWorkflowSummary](
        request_id=request_id,
        service="platform-orchestrator",
        api_version=settings.api_version,
        status="success",
        data=OrchestratedWorkflowSummary.model_validate(updated),
        errors=[],
        metadata={"duration_ms": duration_ms, "run_id": updated.run_id},
    )
