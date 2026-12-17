"""Explicit workflow state machine and PostgreSQL state transition manager."""

import json
from datetime import datetime, timezone
from typing import Any

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.db.models import AuditEvent, WorkflowRun
from app.db.session import DatabaseOperationError
from app.services.orchestrator.error_handler import InvalidWorkflowTransitionError
from app.services.orchestrator.models import WorkflowState

VALID_TRANSITIONS: dict[WorkflowState, set[WorkflowState]] = {
    "CREATED": {"VALIDATING", "FAILED", "CANCELLED"},
    "VALIDATING": {"RUNNING", "FAILED", "CANCELLED"},
    "RUNNING": {"WAITING", "COMPLETED", "FAILED", "CANCELLED"},
    "WAITING": {"COMPLETED", "REJECTED", "FAILED", "CANCELLED"},
    "COMPLETED": set(),
    "REJECTED": set(),
    "FAILED": set(),
    "CANCELLED": set(),
}

_OVERALL_STATUS_BY_STATE: dict[WorkflowState, str] = {
    "CREATED": "CREATED",
    "VALIDATING": "IN_PROGRESS",
    "RUNNING": "IN_PROGRESS",
    "WAITING": "WAITING",
    "COMPLETED": "COMPLETED",
    "REJECTED": "REJECTED",
    "FAILED": "FAILED",
    "CANCELLED": "CANCELLED",
}


class WorkflowStateManager:
    """Validates and persists workflow run state transitions in PostgreSQL."""

    @staticmethod
    def assert_valid_transition(
        current_state: str,
        target_state: WorkflowState,
        *,
        run_id: str | None = None,
    ) -> None:
        allowed = VALID_TRANSITIONS.get(current_state, set())  # type: ignore[arg-type]
        if target_state not in allowed:
            raise InvalidWorkflowTransitionError(current_state, target_state, run_id=run_id)

    def transition(
        self,
        session: Session,
        *,
        run: WorkflowRun,
        target_state: WorkflowState,
        current_step: str | None = None,
        error_code: str | None = None,
        error_message: str | None = None,
        consolidated_output: dict[str, Any] | None = None,
        audit_action: str | None = None,
        audit_outcome: str | None = None,
        actor_id: int | None = None,
        audit_request_id: str | None = None,
    ) -> WorkflowRun:
        """Validate transition, update WorkflowRun in PostgreSQL, and optionally audit."""
        self.assert_valid_transition(run.current_state, target_state, run_id=run.run_id)

        now = datetime.now(timezone.utc)
        run.current_state = target_state
        run.overall_status = _OVERALL_STATUS_BY_STATE[target_state]
        run.current_step = current_step
        run.updated_at = now

        if error_code is not None:
            run.error_code = error_code[:64]
        if error_message is not None:
            run.error_message = error_message[:255]
        if consolidated_output is not None:
            run.result_summary = json.dumps(consolidated_output, ensure_ascii=True)

        try:
            if audit_action and audit_outcome:
                session.add(
                    AuditEvent(
                        actor_id=actor_id,
                        action=audit_action,
                        target=run.workflow_type,
                        outcome=audit_outcome,
                        timestamp=now,
                        request_id=audit_request_id or run.request_id,
                        run_id=run.run_id,
                    )
                )
            session.commit()
            session.refresh(run)
            return run
        except SQLAlchemyError as exc:
            session.rollback()
            raise DatabaseOperationError() from exc
