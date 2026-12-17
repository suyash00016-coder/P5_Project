"""Service Lifecycle diagnostics and administrative control endpoints (v1)."""

from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from app.core.auth import require_admin, require_any_authenticated
from app.core.config import Settings, get_settings
from app.db.models import User
from app.db.session import get_db
from app.observability.request_id import get_request_id
from app.schemas.common import APIResponse
from app.schemas.lifecycle import LifecycleServiceListData, LifecycleServiceStatusOut
from app.services.lifecycle import LifecycleConfigurationError, ServiceLifecycleManager

router = APIRouter(prefix="/lifecycle/services", tags=["lifecycle"])


def _get_lifecycle_manager(request: Request) -> ServiceLifecycleManager:
    manager = getattr(request.app.state, "lifecycle_manager", None)
    if manager is None:
        raise LifecycleConfigurationError("ServiceLifecycleManager is not initialized.")
    return manager


@router.get("", response_model=APIResponse[LifecycleServiceListData])
async def list_lifecycle_services(
    request: Request,
    settings: Settings = Depends(get_settings),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_any_authenticated),
) -> APIResponse[LifecycleServiceListData]:
    """Return safe runtime lifecycle status for allowlisted wrapped services."""
    request_id = getattr(request.state, "request_id", "") or get_request_id()
    manager = _get_lifecycle_manager(request)
    statuses = await manager.list_statuses(db=db, request_id=request_id)
    items = [LifecycleServiceStatusOut.model_validate(item) for item in statuses]
    return APIResponse[LifecycleServiceListData](
        request_id=request_id,
        service="platform-lifecycle",
        api_version=settings.api_version,
        status="success",
        data=LifecycleServiceListData(
            services=items,
            total_count=len(items),
            single_worker_enforced=True,
        ),
        errors=[],
        metadata={"requested_by": current_user.username},
    )


@router.get("/{service_name}", response_model=APIResponse[LifecycleServiceStatusOut])
async def get_lifecycle_service(
    service_name: str,
    request: Request,
    settings: Settings = Depends(get_settings),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_any_authenticated),
) -> APIResponse[LifecycleServiceStatusOut]:
    """Return safe lifecycle status for a single allowlisted wrapped service."""
    request_id = getattr(request.state, "request_id", "") or get_request_id()
    manager = _get_lifecycle_manager(request)
    item = await manager.get_service_status(service_name, db=db, request_id=request_id)
    return APIResponse[LifecycleServiceStatusOut](
        request_id=request_id,
        service="platform-lifecycle",
        api_version=settings.api_version,
        status="success",
        data=LifecycleServiceStatusOut.model_validate(item),
        errors=[],
        metadata={"requested_by": current_user.username},
    )


@router.post("/{service_name}/start", response_model=APIResponse[LifecycleServiceStatusOut])
async def start_lifecycle_service(
    service_name: str,
    request: Request,
    settings: Settings = Depends(get_settings),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin),
) -> APIResponse[LifecycleServiceStatusOut]:
    """Admin-only: start an allowlisted wrapped service on demand and verify health."""
    request_id = getattr(request.state, "request_id", "") or get_request_id()
    manager = _get_lifecycle_manager(request)
    item = await manager.start_service(
        service_name,
        db=db,
        request_id=request_id,
        actor_id=current_user.id,
    )
    status_view = await manager.get_service_status(
        service_name, db=db, request_id=request_id
    )
    return APIResponse[LifecycleServiceStatusOut](
        request_id=request_id,
        service="platform-lifecycle",
        api_version=settings.api_version,
        status="success",
        data=LifecycleServiceStatusOut.model_validate(status_view),
        errors=[],
        metadata={"started_by": current_user.username, "action": "start"},
    )


@router.post("/{service_name}/stop", response_model=APIResponse[LifecycleServiceStatusOut])
async def stop_lifecycle_service(
    service_name: str,
    request: Request,
    settings: Settings = Depends(get_settings),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin),
) -> APIResponse[LifecycleServiceStatusOut]:
    """Admin-only: stop a wrapped service started by this platform instance."""
    request_id = getattr(request.state, "request_id", "") or get_request_id()
    manager = _get_lifecycle_manager(request)
    await manager.stop_service(
        service_name,
        db=db,
        request_id=request_id,
        actor_id=current_user.id,
    )
    status_view = await manager.get_service_status(
        service_name, db=db, request_id=request_id
    )
    return APIResponse[LifecycleServiceStatusOut](
        request_id=request_id,
        service="platform-lifecycle",
        api_version=settings.api_version,
        status="success",
        data=LifecycleServiceStatusOut.model_validate(status_view),
        errors=[],
        metadata={"stopped_by": current_user.username, "action": "stop"},
    )
