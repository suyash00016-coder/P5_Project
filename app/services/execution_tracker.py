"""PostgreSQL persistence for individual service execution runs, steps, and audit events."""

from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, selectinload

from app.db.models import AuditEvent, WorkflowRun, WorkflowStep
from app.db.session import DatabaseOperationError

_STATE_ON_SUCCESS = {
    "document-intelligence": "DOCUMENT_SERVICE_COMPLETE",
    "risk-ai": "RISK_SERVICE_COMPLETE",
    "voice-ai": "VOICE_SERVICE_COMPLETE",
    "agentic-workflow": "REVIEW_PENDING",
}


def _sanitize_summary(summary: str, max_length: int = 240) -> str:
    cleaned = " ".join(summary.split())
    return cleaned[:max_length]


def start_service_execution(
    session: Session,
    *,
    request_id: str,
    service_name: str,
    step_name: str,
    run_id: str | None = None,
) -> tuple[WorkflowRun, WorkflowStep]:
    """Create and persist an initial WorkflowRun and WorkflowStep record."""
    now = datetime.now(timezone.utc)
    resolved_run_id = run_id or f"run_{uuid4().hex[:16]}"

    run = WorkflowRun(
        run_id=resolved_run_id,
        request_id=request_id,
        current_state="VALIDATED",
        overall_status="IN_PROGRESS",
        created_at=now,
        updated_at=now,
    )
    step = WorkflowStep(
        run_id=resolved_run_id,
        service_name=service_name,
        step_name=step_name,
        status="STARTED",
        started_at=now,
    )
    try:
        session.add(run)
        session.add(step)
        session.commit()
        session.refresh(run)
        session.refresh(step)
        return run, step
    except SQLAlchemyError as exc:
        session.rollback()
        raise DatabaseOperationError() from exc


def complete_service_execution(
    session: Session,
    *,
    run: WorkflowRun,
    step: WorkflowStep,
    output_summary: str,
    actor_id: int | None = None,
) -> None:
    """Persist successful completion of a service step and emit an audit event."""
    now = datetime.now(timezone.utc)
    step.status = "SUCCEEDED"
    step.ended_at = now
    step.error_code = None
    step.output_summary = _sanitize_summary(output_summary)

    run.current_state = _STATE_ON_SUCCESS.get(step.service_name, "COMPLETED")
    run.overall_status = "COMPLETED"
    run.updated_at = now

    audit = AuditEvent(
        actor_id=actor_id,
        action="SERVICE_INVOCATION",
        target=step.service_name,
        outcome="SUCCESS",
        timestamp=now,
        request_id=run.request_id,
        run_id=run.run_id,
    )
    try:
        session.add(audit)
        session.commit()
    except SQLAlchemyError as exc:
        session.rollback()
        raise DatabaseOperationError() from exc


def fail_service_execution(
    session: Session,
    *,
    run: WorkflowRun,
    step: WorkflowStep,
    error_code: str,
    output_summary: str,
    outcome: str = "FAILED",
    actor_id: int | None = None,
) -> None:
    """Persist failed service step with standardized error code and audit event."""
    now = datetime.now(timezone.utc)
    step.status = "FAILED"
    step.ended_at = now
    step.error_code = error_code
    step.output_summary = _sanitize_summary(output_summary)

    run.current_state = "FAILED"
    run.overall_status = "FAILED"
    run.updated_at = now

    audit = AuditEvent(
        actor_id=actor_id,
        action="SERVICE_INVOCATION",
        target=step.service_name,
        outcome=outcome,
        timestamp=now,
        request_id=run.request_id,
        run_id=run.run_id,
    )
    try:
        session.add(audit)
        session.commit()
    except SQLAlchemyError as exc:
        session.rollback()
        raise DatabaseOperationError() from exc


def record_blocked_execution(
    session: Session,
    *,
    request_id: str,
    service_name: str,
    step_name: str,
    error_code: str,
    output_summary: str,
    actor_id: int | None = None,
) -> str:
    """Persist a blocked invocation (for example, disabled service) with an audit event."""
    now = datetime.now(timezone.utc)
    run_id = f"run_{uuid4().hex[:16]}"
    run = WorkflowRun(
        run_id=run_id,
        request_id=request_id,
        current_state="FAILED",
        overall_status="FAILED",
        created_at=now,
        updated_at=now,
    )
    step = WorkflowStep(
        run_id=run_id,
        service_name=service_name,
        step_name=step_name,
        status="FAILED",
        started_at=now,
        ended_at=now,
        error_code=error_code,
        output_summary=_sanitize_summary(output_summary),
    )
    audit = AuditEvent(
        actor_id=actor_id,
        action="SERVICE_INVOCATION",
        target=service_name,
        outcome="BLOCKED",
        timestamp=now,
        request_id=request_id,
        run_id=run_id,
    )
    try:
        session.add(run)
        session.add(step)
        session.add(audit)
        session.commit()
        return run_id
    except SQLAlchemyError as exc:
        session.rollback()
        raise DatabaseOperationError() from exc


def list_workflow_runs(
    session: Session,
    *,
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[WorkflowRun], int]:
    """Return persisted workflow runs ordered newest-first alongside total count."""
    try:
        total = session.scalar(select(func.count()).select_from(WorkflowRun)) or 0
        stmt = (
            select(WorkflowRun)
            .order_by(WorkflowRun.created_at.desc())
            .offset(offset)
            .limit(limit)
        )
        runs = list(session.scalars(stmt).all())
        return runs, int(total)
    except SQLAlchemyError as exc:
        raise DatabaseOperationError() from exc


def get_workflow_run(session: Session, run_id: str) -> WorkflowRun | None:
    """Fetch a single WorkflowRun with all persisted WorkflowStep records."""
    try:
        stmt = (
            select(WorkflowRun)
            .options(selectinload(WorkflowRun.steps))
            .where(WorkflowRun.run_id == run_id)
        )
        return session.scalar(stmt)
    except SQLAlchemyError as exc:
        raise DatabaseOperationError() from exc
