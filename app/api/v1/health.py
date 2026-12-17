"""Platform, PostgreSQL, and dependency health check endpoint (v1)."""

import asyncio
import time
from typing import Literal

from fastapi import APIRouter, Depends, Request

from app.adapters.agentic_workflow import AgenticWorkflowAdapter
from app.adapters.document_ai import DocumentAIAdapter
from app.adapters.risk_ai import RiskAIAdapter
from app.adapters.voice_ai import VoiceAIAdapter
from app.api.v1.deps import (
    build_adapter_from_record,
    get_agentic_workflow_adapter,
    get_document_ai_adapter,
    get_risk_ai_adapter,
    get_voice_ai_adapter,
)
from app.core.config import Settings, get_settings
from app.db.models import ServiceRegistry
from app.db.session import DatabaseManager, DatabaseOperationError
from app.observability.request_id import get_request_id
from app.schemas.common import APIResponse
from app.schemas.health import DependencyHealth, HealthData
from app.services.registry import list_services

router = APIRouter(tags=["health"])


async def _check_single_service(
    *,
    service_name: str,
    record: ServiceRegistry | None,
    override_fn,
    fallback_adapter,
    settings: Settings,
    request_id: str,
) -> DependencyHealth:
    if record is not None and not record.enabled:
        mode: Literal["mock", "real"] = "real" if record.mode == "real" else "mock"
        return DependencyHealth(
            service_name=service_name,
            status="unavailable",
            mode=mode,
            error_code="SERVICE_DISABLED",
            detail="Service is disabled in registry",
        )
    if override_fn is not None:
        adapter = override_fn()
    elif record is not None:
        adapter = build_adapter_from_record(record, settings)
    else:
        adapter = fallback_adapter
    return await adapter.health_check(request_id)


@router.get("/health", response_model=APIResponse[HealthData])
async def check_health(
    request: Request,
    settings: Settings = Depends(get_settings),
) -> APIResponse[HealthData]:
    """Check PostgreSQL connectivity and all registered downstream AI services."""
    start = time.perf_counter()
    request_id = getattr(request.state, "request_id", "") or get_request_id()

    db_manager: DatabaseManager | None = getattr(request.app.state, "db_manager", None)
    db_healthy = False
    registry_map: dict[str, ServiceRegistry] = {}

    if db_manager is not None and db_manager.check_connectivity():
        try:
            with db_manager.session_scope() as session:
                records = list_services(session)
                registry_map = {item.service_name: item for item in records}
            db_healthy = True
        except DatabaseOperationError:
            db_healthy = False

    overrides = request.app.dependency_overrides
    doc_health, risk_health, voice_health, workflow_health = await asyncio.gather(
        _check_single_service(
            service_name="document-intelligence",
            record=registry_map.get("document-intelligence"),
            override_fn=overrides.get(get_document_ai_adapter),
            fallback_adapter=DocumentAIAdapter(settings=settings),
            settings=settings,
            request_id=request_id,
        ),
        _check_single_service(
            service_name="risk-ai",
            record=registry_map.get("risk-ai"),
            override_fn=overrides.get(get_risk_ai_adapter),
            fallback_adapter=RiskAIAdapter(settings=settings),
            settings=settings,
            request_id=request_id,
        ),
        _check_single_service(
            service_name="voice-ai",
            record=registry_map.get("voice-ai"),
            override_fn=overrides.get(get_voice_ai_adapter),
            fallback_adapter=VoiceAIAdapter(settings=settings),
            settings=settings,
            request_id=request_id,
        ),
        _check_single_service(
            service_name="agentic-workflow",
            record=registry_map.get("agentic-workflow"),
            override_fn=overrides.get(get_agentic_workflow_adapter),
            fallback_adapter=AgenticWorkflowAdapter(settings=settings),
            settings=settings,
            request_id=request_id,
        ),
    )

    duration_ms = round((time.perf_counter() - start) * 1000.0, 2)
    dependencies = {
        "document-intelligence": doc_health,
        "risk-ai": risk_health,
        "voice-ai": voice_health,
        "agentic-workflow": workflow_health,
    }
    platform_status: Literal["healthy", "degraded"] = (
        "healthy"
        if db_healthy and all(dep.status == "healthy" for dep in dependencies.values())
        else "degraded"
    )
    health_data = HealthData(
        platform_status=platform_status,
        environment=settings.app_env,
        dependencies=dependencies,
    )

    return APIResponse[HealthData](
        request_id=request_id,
        service="platform-gateway",
        api_version=settings.api_version,
        status="success",
        data=health_data,
        errors=[],
        metadata={
            "duration_ms": duration_ms,
            "platform_status": platform_status,
            "database_status": "healthy" if db_healthy else "unavailable",
        },
    )
