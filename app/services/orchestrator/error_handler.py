"""Standardized workflow orchestration errors and failure translation."""

from app.adapters.base import PlatformAdapterError
from app.db.session import DatabaseOperationError
from app.services.registry import ServiceDisabledError, ServiceNotFoundError


class WorkflowOrchestrationError(Exception):
    """Normalized exception raised during bounded workflow execution."""

    def __init__(
        self,
        *,
        code: str,
        message: str,
        http_status: int,
        retryable: bool = False,
        run_id: str | None = None,
        extra_metadata: dict[str, object] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.http_status = http_status
        self.retryable = retryable
        self.run_id = run_id
        self.extra_metadata = extra_metadata or {}


class WorkflowValidationError(WorkflowOrchestrationError):
    """Raised when workflow inputs or intermediate step mappings fail validation."""

    def __init__(self, message: str, *, code: str = "STEP_INPUT_VALIDATION_FAILED", run_id: str | None = None) -> None:
        super().__init__(
            code=code,
            message=message,
            http_status=422,
            retryable=False,
            run_id=run_id,
        )


class WorkflowNotFoundError(WorkflowOrchestrationError):
    """Raised when a workflow run_id or definition does not exist."""

    def __init__(self, run_id: str) -> None:
        super().__init__(
            code="WORKFLOW_NOT_FOUND",
            message=f"Workflow run '{run_id}' was not found.",
            http_status=404,
            retryable=False,
        )


class DuplicateWorkflowError(WorkflowOrchestrationError):
    """Raised when an idempotency_key matches an existing workflow run."""

    def __init__(self, idempotency_key: str, existing_run_id: str) -> None:
        super().__init__(
            code="DUPLICATE_IDEMPOTENCY_KEY",
            message=f"Workflow with idempotency_key '{idempotency_key}' already exists.",
            http_status=409,
            retryable=False,
            extra_metadata={"existing_run_id": existing_run_id},
        )


class InvalidWorkflowTransitionError(WorkflowOrchestrationError):
    """Raised when a requested workflow state transition is not permitted."""

    def __init__(self, current_state: str, target_state: str, run_id: str | None = None) -> None:
        super().__init__(
            code="INVALID_STATE_TRANSITION",
            message=f"Cannot transition workflow from '{current_state}' to '{target_state}'.",
            http_status=409,
            retryable=False,
            run_id=run_id,
        )


class DuplicateReviewError(WorkflowOrchestrationError):
    """Raised when a workflow run already has a recorded human-review decision."""

    def __init__(self, existing_decision: str, run_id: str) -> None:
        super().__init__(
            code="DUPLICATE_REVIEW_DECISION",
            message=f"Workflow run '{run_id}' already has a recorded review decision ({existing_decision}).",
            http_status=409,
            retryable=False,
            run_id=run_id,
        )


class WorkflowNotWaitingError(WorkflowOrchestrationError):
    """Raised when a review decision targets a workflow not in WAITING state."""

    def __init__(self, current_state: str, run_id: str) -> None:
        super().__init__(
            code="WORKFLOW_NOT_WAITING",
            message=f"Workflow run '{run_id}' is in '{current_state}' state and cannot be reviewed.",
            http_status=409,
            retryable=False,
            run_id=run_id,
        )


class SelfReviewForbiddenError(WorkflowOrchestrationError):
    """Raised when a user attempts to approve a workflow they initiated."""

    def __init__(self, run_id: str) -> None:
        super().__init__(
            code="SELF_REVIEW_FORBIDDEN",
            message="Users cannot approve a workflow they initiated.",
            http_status=403,
            retryable=False,
            run_id=run_id,
        )


class WorkflowErrorHandler:
    """Translates adapter, registry, validation, and DB exceptions into WorkflowOrchestrationError."""

    @staticmethod
    def normalize(exc: Exception, *, run_id: str | None = None) -> WorkflowOrchestrationError:
        if isinstance(exc, WorkflowOrchestrationError):
            if run_id and exc.run_id is None:
                exc.run_id = run_id
            return exc
        if isinstance(exc, ServiceDisabledError):
            return WorkflowOrchestrationError(
                code=exc.code,
                message=exc.message,
                http_status=exc.http_status,
                retryable=False,
                run_id=run_id,
            )
        if isinstance(exc, ServiceNotFoundError):
            return WorkflowOrchestrationError(
                code=exc.code,
                message=exc.message,
                http_status=422,
                retryable=False,
                run_id=run_id,
            )
        if isinstance(exc, PlatformAdapterError):
            return WorkflowOrchestrationError(
                code=exc.code,
                message=exc.message,
                http_status=exc.http_status,
                retryable=exc.retryable,
                run_id=run_id,
            )
        if isinstance(exc, DatabaseOperationError):
            return WorkflowOrchestrationError(
                code=exc.code,
                message=exc.message,
                http_status=exc.http_status,
                retryable=exc.retryable,
                run_id=run_id,
            )
        return WorkflowOrchestrationError(
            code="WORKFLOW_EXECUTION_ERROR",
            message="Workflow execution failed due to an unexpected internal error.",
            http_status=500,
            retryable=False,
            run_id=run_id,
        )
