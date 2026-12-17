"""Core data structures for bounded workflow orchestration."""

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal

WorkflowState = Literal[
    "CREATED",
    "VALIDATING",
    "RUNNING",
    "WAITING",
    "COMPLETED",
    "REJECTED",
    "FAILED",
    "CANCELLED",
]


@dataclass(frozen=True)
class WorkflowStepSpec:
    """Static definition of a single bounded workflow step."""

    step_name: str
    service_name: str
    required: bool = True
    retryable_on_transient: bool = True
    max_retries: int = 1


@dataclass(frozen=True)
class WorkflowDefinition:
    """Predefined, bounded sequential workflow specification."""

    workflow_type: str
    description: str
    steps: tuple[WorkflowStepSpec, ...]
    max_steps: int = 4


@dataclass
class WorkflowContext:
    """Mutable execution context isolated to a single workflow run."""

    run_id: str
    request_id: str
    workflow_type: str
    actor_id: int | None
    idempotency_key: str | None
    step_outputs: dict[str, Any] = field(default_factory=dict)
    completed_steps: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


@dataclass
class WorkflowResult:
    """Consolidated non-sensitive result returned by WorkflowEngine."""

    run_id: str
    request_id: str
    workflow_type: str
    current_state: WorkflowState
    overall_status: str
    current_step: str | None
    idempotency_key: str | None
    consolidated_output: dict[str, Any]
    error_code: str | None = None
    error_message: str | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None
