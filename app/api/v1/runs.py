"""Persisted workflow run and step inspection routes (v1)."""

import time

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from app.core.auth import require_any_authenticated
from app.core.config import Settings, get_settings
from app.db.models import User
from app.db.session import get_db
from app.observability.request_id import REQUEST_ID_HEADER, get_request_id
from app.schemas.common import APIResponse, ErrorDetail
from app.schemas.runs import (
    WorkflowRunDetailOut,
    WorkflowRunListData,
    WorkflowRunOut,
)
from app.services.execution_tracker import get_workflow_run, list_workflow_runs

router = APIRouter(prefix="/runs", tags=["runs"])


@router.get("", response_model=APIResponse[WorkflowRunListData])
async def get_runs(
    request: Request,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    settings: Settings = Depends(get_settings),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_any_authenticated),
) -> APIResponse[WorkflowRunListData]:
    """Return persisted execution run history ordered newest-first."""
    start = time.perf_counter()
    request_id = getattr(request.state, "request_id", "") or get_request_id()
    runs, total = list_workflow_runs(db, limit=limit, offset=offset)
    run_items = [WorkflowRunOut.model_validate(item) for item in runs]
    duration_ms = round((time.perf_counter() - start) * 1000.0, 2)

    return APIResponse[WorkflowRunListData](
        request_id=request_id,
        service="platform-gateway",
        api_version=settings.api_version,
        status="success",
        data=WorkflowRunListData(
            runs=run_items,
            total=total,
            limit=limit,
            offset=offset,
        ),
        errors=[],
        metadata={"duration_ms": duration_ms, "source": "postgresql"},
    )


@router.get("/{run_id}", response_model=APIResponse[WorkflowRunDetailOut])
async def get_run_detail(
    run_id: str,
    request: Request,
    settings: Settings = Depends(get_settings),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_any_authenticated),
) -> APIResponse[WorkflowRunDetailOut] | JSONResponse:
    """Return details and recorded execution steps for a single run_id."""
    start = time.perf_counter()
    request_id = getattr(request.state, "request_id", "") or get_request_id()
    run = get_workflow_run(db, run_id)
    duration_ms = round((time.perf_counter() - start) * 1000.0, 2)

    if run is None:
        error_body = APIResponse[None](
            request_id=request_id,
            service="platform-gateway",
            api_version=settings.api_version,
            status="error",
            data=None,
            errors=[
                ErrorDetail(
                    code="RUN_NOT_FOUND",
                    message=f"Workflow run '{run_id}' was not found.",
                )
            ],
            metadata={"retryable": False, "duration_ms": duration_ms},
        )
        return JSONResponse(
            status_code=404,
            content=error_body.model_dump(mode="json"),
            headers={REQUEST_ID_HEADER: request_id},
        )

    detail = WorkflowRunDetailOut.model_validate(run)
    return APIResponse[WorkflowRunDetailOut](
        request_id=request_id,
        service="platform-gateway",
        api_version=settings.api_version,
        status="success",
        data=detail,
        errors=[],
        metadata={"duration_ms": duration_ms, "source": "postgresql"},
    )
