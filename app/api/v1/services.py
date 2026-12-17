"""Service Registry inspection and controlled Admin mode-selection routes (v1)."""

import time
from typing import Literal

from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from app.core.auth import require_admin, require_any_authenticated
from app.core.config import Settings, get_settings
from app.db.models import User
from app.db.session import get_db
from app.observability.request_id import get_request_id
from app.schemas.common import APIResponse
from app.schemas.registry import (
    ServiceListData,
    ServiceModeUpdateRequest,
    ServiceRegistryOut,
)
from app.services.lifecycle import ServiceLifecycleManager
from app.services.registry import (
    InvalidServiceConfigError,
    get_service,
    list_services,
    set_service_mode,
)

router = APIRouter(prefix="/services", tags=["services"])


def _resolve_target_base_url(
    service_name: str,
    mode: Literal["mock", "real"],
    settings: Settings,
    lifecycle_manager: ServiceLifecycleManager | None,
) -> str:
    if mode == "mock":
        mock_urls = {
            "document-intelligence": settings.document_ai_base_url,
            "risk-ai": settings.risk_ai_base_url,
            "voice-ai": settings.voice_ai_base_url,
            "agentic-workflow": settings.agentic_workflow_base_url,
        }
        if service_name in mock_urls:
            return mock_urls[service_name]
        raise InvalidServiceConfigError(
            f"No default mock base_url configured for service '{service_name}'."
        )

    if lifecycle_manager is None or service_name not in lifecycle_manager.catalog:
        raise InvalidServiceConfigError(
            f"Service '{service_name}' has no allowlisted real wrapper configuration."
        )
    return lifecycle_manager.catalog[service_name].base_url


@router.get("", response_model=APIResponse[ServiceListData])
async def get_registered_services(
    request: Request,
    settings: Settings = Depends(get_settings),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_any_authenticated),
) -> APIResponse[ServiceListData]:
    """List registered AI services and non-sensitive configuration from PostgreSQL."""
    start = time.perf_counter()
    request_id = getattr(request.state, "request_id", "") or get_request_id()
    records = list_services(db)
    services = [ServiceRegistryOut.model_validate(item) for item in records]
    duration_ms = round((time.perf_counter() - start) * 1000.0, 2)

    return APIResponse[ServiceListData](
        request_id=request_id,
        service="platform-gateway",
        api_version=settings.api_version,
        status="success",
        data=ServiceListData(services=services, total=len(services)),
        errors=[],
        metadata={"duration_ms": duration_ms, "source": "postgresql"},
    )


@router.get("/{service_name}", response_model=APIResponse[ServiceRegistryOut])
async def get_registered_service_detail(
    service_name: str,
    request: Request,
    settings: Settings = Depends(get_settings),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_any_authenticated),
) -> APIResponse[ServiceRegistryOut]:
    """Return details for a specific registered service."""
    start = time.perf_counter()
    request_id = getattr(request.state, "request_id", "") or get_request_id()
    record = get_service(db, service_name)
    service_out = ServiceRegistryOut.model_validate(record)
    duration_ms = round((time.perf_counter() - start) * 1000.0, 2)

    return APIResponse[ServiceRegistryOut](
        request_id=request_id,
        service="platform-gateway",
        api_version=settings.api_version,
        status="success",
        data=service_out,
        errors=[],
        metadata={"duration_ms": duration_ms, "source": "postgresql"},
    )


@router.patch("/{service_name}/mode", response_model=APIResponse[ServiceRegistryOut])
async def update_registered_service_mode(
    service_name: str,
    payload: ServiceModeUpdateRequest,
    request: Request,
    settings: Settings = Depends(get_settings),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin),
) -> APIResponse[ServiceRegistryOut]:
    """Admin-only: switch a registered service between 'mock' and 'real' and persist in PostgreSQL."""
    start = time.perf_counter()
    request_id = getattr(request.state, "request_id", "") or get_request_id()

    # Validate service exists in registry before resolving mode URL or stopping managed child
    get_service(db, service_name)
    lifecycle_manager: ServiceLifecycleManager | None = getattr(
        request.app.state, "lifecycle_manager", None
    )
    target_base_url = _resolve_target_base_url(
        service_name, payload.mode, settings, lifecycle_manager
    )

    if payload.mode == "mock" and lifecycle_manager is not None:
        if service_name in lifecycle_manager.catalog:
            status_view = await lifecycle_manager.get_service_status(
                service_name, db=db, request_id=request_id
            )
            if status_view.managed_by_platform:
                await lifecycle_manager.stop_service(
                    service_name,
                    db=db,
                    request_id=request_id,
                    actor_id=current_user.id,
                )

    record = set_service_mode(
        db,
        service_name,
        mode=payload.mode,
        base_url=target_base_url,
        request_id=request_id,
        actor_id=current_user.id,
    )
    service_out = ServiceRegistryOut.model_validate(record)
    duration_ms = round((time.perf_counter() - start) * 1000.0, 2)

    return APIResponse[ServiceRegistryOut](
        request_id=request_id,
        service="platform-gateway",
        api_version=settings.api_version,
        status="success",
        data=service_out,
        errors=[],
        metadata={
            "duration_ms": duration_ms,
            "source": "postgresql",
            "mode": record.mode,
            "updated_by": current_user.username,
        },
    )
