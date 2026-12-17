"""Shared execution persistence wrapper for individual AI service endpoints."""

from collections.abc import Awaitable, Callable
from typing import TypeVar

from sqlalchemy.orm import Session

from app.adapters.base import PlatformAdapterError
from app.services.execution_tracker import (
    complete_service_execution,
    fail_service_execution,
    record_blocked_execution,
    start_service_execution,
)
from app.services.lifecycle import LifecycleError, ServiceLifecycleManager
from app.services.registry import ServiceDisabledError, require_enabled_service

DataT = TypeVar("DataT")


async def execute_persisted_service_call(
    *,
    db: Session,
    request_id: str,
    service_name: str,
    step_name: str,
    invoke_fn: Callable[[], Awaitable[tuple[DataT, float]]],
    summary_fn: Callable[[DataT], str],
    actor_id: int | None = None,
    lifecycle_manager: ServiceLifecycleManager | None = None,
) -> tuple[DataT, float, str]:
    """Enforce registry enablement, ensure real service readiness, invoke adapter, and persist."""
    try:
        require_enabled_service(db, service_name)
    except ServiceDisabledError as exc:
        run_id = record_blocked_execution(
            db,
            request_id=request_id,
            service_name=service_name,
            step_name=step_name,
            error_code=exc.code,
            output_summary=exc.message,
            actor_id=actor_id,
        )
        setattr(exc, "run_id", run_id)
        raise

    run, step = start_service_execution(
        db,
        request_id=request_id,
        service_name=service_name,
        step_name=step_name,
    )

    try:
        if lifecycle_manager is not None:
            await lifecycle_manager.ensure_service_ready(
                db,
                service_name,
                request_id=request_id,
                actor_id=actor_id,
            )
        data, duration_ms = await invoke_fn()
    except (PlatformAdapterError, LifecycleError) as exc:
        fail_service_execution(
            db,
            run=run,
            step=step,
            error_code=exc.code,
            output_summary=exc.message,
            actor_id=actor_id,
        )
        setattr(exc, "run_id", run.run_id)
        raise

    complete_service_execution(
        db,
        run=run,
        step=step,
        output_summary=summary_fn(data),
        actor_id=actor_id,
    )
    return data, duration_ms, run.run_id
