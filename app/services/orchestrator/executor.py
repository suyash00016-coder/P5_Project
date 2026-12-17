"""Bounded step executor with registry checks, retries, and PostgreSQL step tracking."""

from collections.abc import Awaitable, Callable
from datetime import datetime, timezone
from typing import TypeVar

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.adapters.base import PlatformAdapterError
from app.core.config import Settings
from app.db.models import AuditEvent, WorkflowRun, WorkflowStep
from app.db.session import DatabaseOperationError
from app.services.orchestrator.error_handler import (
    WorkflowErrorHandler,
    WorkflowOrchestrationError,
)
from app.services.orchestrator.models import WorkflowStepSpec
from app.services.registry import require_enabled_service

DataT = TypeVar("DataT")
_TRANSIENT_CODES = {"SERVICE_TIMEOUT", "SERVICE_UNAVAILABLE"}


def _safe_summary(text_value: str, max_len: int = 240) -> str:
    return " ".join(text_value.split())[:max_len]


class WorkflowStepExecutor:
    """Executes individual AI service steps with bounded transient retries."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    async def execute_step(
        self,
        session: Session,
        *,
        run: WorkflowRun,
        step_spec: WorkflowStepSpec,
        invoke_fn: Callable[[], Awaitable[tuple[DataT, float]]],
        summary_fn: Callable[[DataT], str],
        actor_id: int | None,
    ) -> tuple[DataT, float]:
        """Run one workflow step, persisting start/retry/success/failure in PostgreSQL."""
        now = datetime.now(timezone.utc)
        run.current_step = step_spec.step_name
        run.updated_at = now

        step = WorkflowStep(
            run_id=run.run_id,
            service_name=step_spec.service_name,
            step_name=step_spec.step_name,
            status="STARTED",
            retry_count=0,
            started_at=now,
        )
        try:
            session.add(step)
            session.commit()
            session.refresh(step)
        except SQLAlchemyError as exc:
            session.rollback()
            raise DatabaseOperationError() from exc

        try:
            require_enabled_service(session, step_spec.service_name)
        except Exception as exc:
            normalized = WorkflowErrorHandler.normalize(exc, run_id=run.run_id)
            self._persist_step_failure(
                session,
                run=run,
                step=step,
                error_code=normalized.code,
                summary=normalized.message,
                actor_id=actor_id,
                outcome="BLOCKED",
            )
            raise normalized from exc

        max_retries = (
            min(step_spec.max_retries, self._settings.workflow_max_step_retries)
            if step_spec.retryable_on_transient
            else 0
        )

        attempts = 0
        while True:
            try:
                data, duration_ms = await invoke_fn()
                break
            except PlatformAdapterError as exc:
                is_transient = exc.retryable and exc.code in _TRANSIENT_CODES
                if is_transient and attempts < max_retries:
                    attempts += 1
                    step.retry_count = attempts
                    try:
                        session.commit()
                    except SQLAlchemyError as db_exc:
                        session.rollback()
                        raise DatabaseOperationError() from db_exc
                    continue

                normalized = WorkflowErrorHandler.normalize(exc, run_id=run.run_id)
                self._persist_step_failure(
                    session,
                    run=run,
                    step=step,
                    error_code=normalized.code,
                    summary=normalized.message,
                    actor_id=actor_id,
                    outcome="FAILED",
                )
                raise normalized from exc
            except Exception as exc:
                normalized = WorkflowErrorHandler.normalize(exc, run_id=run.run_id)
                self._persist_step_failure(
                    session,
                    run=run,
                    step=step,
                    error_code=normalized.code,
                    summary=normalized.message,
                    actor_id=actor_id,
                    outcome="FAILED",
                )
                raise normalized from exc

        done_at = datetime.now(timezone.utc)
        step.status = "SUCCEEDED"
        step.ended_at = done_at
        step.error_code = None
        step.output_summary = _safe_summary(summary_fn(data))

        try:
            session.add(
                AuditEvent(
                    actor_id=actor_id,
                    action="WORKFLOW_STEP",
                    target=f"{step_spec.step_name}:{step_spec.service_name}",
                    outcome="SUCCESS",
                    timestamp=done_at,
                    request_id=run.request_id,
                    run_id=run.run_id,
                )
            )
            session.commit()
        except SQLAlchemyError as exc:
            session.rollback()
            raise DatabaseOperationError() from exc

        return data, duration_ms

    @staticmethod
    def _persist_step_failure(
        session: Session,
        *,
        run: WorkflowRun,
        step: WorkflowStep,
        error_code: str,
        summary: str,
        actor_id: int | None,
        outcome: str,
    ) -> None:
        failed_at = datetime.now(timezone.utc)
        step.status = "FAILED"
        step.ended_at = failed_at
        step.error_code = error_code[:64]
        step.output_summary = _safe_summary(summary)

        try:
            session.add(
                AuditEvent(
                    actor_id=actor_id,
                    action="WORKFLOW_STEP",
                    target=f"{step.step_name}:{step.service_name}",
                    outcome=outcome,
                    timestamp=failed_at,
                    request_id=run.request_id,
                    run_id=run.run_id,
                )
            )
            session.commit()
        except SQLAlchemyError as exc:
            session.rollback()
            raise DatabaseOperationError() from exc
