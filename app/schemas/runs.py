"""Pydantic contracts for persisted workflow runs and step history."""

from datetime import datetime

from pydantic import BaseModel, ConfigDict


class WorkflowStepOut(BaseModel):
    """Serialized view of an executed service step."""

    model_config = ConfigDict(from_attributes=True, extra="forbid")

    id: int
    run_id: str
    service_name: str
    step_name: str
    status: str
    retry_count: int = 0
    started_at: datetime
    ended_at: datetime | None = None
    error_code: str | None = None
    output_summary: str | None = None


class WorkflowRunOut(BaseModel):
    """Summary view of a persisted execution run."""

    model_config = ConfigDict(from_attributes=True, extra="forbid")

    run_id: str
    request_id: str
    workflow_type: str = "single_service"
    current_state: str
    overall_status: str
    current_step: str | None = None
    error_code: str | None = None
    created_at: datetime
    updated_at: datetime


class WorkflowRunDetailOut(WorkflowRunOut):
    """Detailed run view including recorded execution steps."""

    steps: list[WorkflowStepOut]


class WorkflowRunListData(BaseModel):
    """Paginated list payload returned by GET /api/v1/runs."""

    model_config = ConfigDict(extra="forbid")

    runs: list[WorkflowRunOut]
    total: int
    limit: int
    offset: int
