"""Admin-only user management endpoints (v1)."""

import time

from fastapi import APIRouter, Depends, Request, status
from sqlalchemy.orm import Session

from app.core.auth import require_admin
from app.core.config import Settings, get_settings
from app.db.models import User
from app.db.session import get_db
from app.observability.request_id import get_request_id
from app.schemas.auth import (
    UserCreateRequest,
    UserListData,
    UserOut,
    UserStatusUpdateRequest,
)
from app.schemas.common import APIResponse
from app.services.user_service import (
    create_user,
    get_user_by_id,
    list_users,
    update_user_status,
)

router = APIRouter(prefix="/users", tags=["users"])


@router.post(
    "",
    response_model=APIResponse[UserOut],
    status_code=status.HTTP_201_CREATED,
)
async def admin_create_user(
    payload: UserCreateRequest,
    request: Request,
    settings: Settings = Depends(get_settings),
    db: Session = Depends(get_db),
    current_admin: User = Depends(require_admin),
) -> APIResponse[UserOut]:
    """Create a new platform user (Admin only; no public self-registration)."""
    start = time.perf_counter()
    request_id = getattr(request.state, "request_id", "") or get_request_id()
    created = create_user(
        db,
        username=payload.username,
        email=payload.email,
        password=payload.password,
        role=payload.role,
        is_active=payload.is_active,
        actor_id=current_admin.id,
        request_id=request_id,
    )
    duration_ms = round((time.perf_counter() - start) * 1000.0, 2)

    return APIResponse[UserOut](
        request_id=request_id,
        service="platform-auth",
        api_version=settings.api_version,
        status="success",
        data=UserOut.model_validate(created),
        errors=[],
        metadata={"duration_ms": duration_ms},
    )


@router.get("", response_model=APIResponse[UserListData])
async def admin_list_users(
    request: Request,
    settings: Settings = Depends(get_settings),
    db: Session = Depends(get_db),
    current_admin: User = Depends(require_admin),
) -> APIResponse[UserListData]:
    """List all platform users without exposing password hashes (Admin only)."""
    start = time.perf_counter()
    request_id = getattr(request.state, "request_id", "") or get_request_id()
    users = list_users(db)
    user_items = [UserOut.model_validate(item) for item in users]
    duration_ms = round((time.perf_counter() - start) * 1000.0, 2)

    return APIResponse[UserListData](
        request_id=request_id,
        service="platform-auth",
        api_version=settings.api_version,
        status="success",
        data=UserListData(users=user_items, total=len(user_items)),
        errors=[],
        metadata={"duration_ms": duration_ms},
    )


@router.get("/{user_id}", response_model=APIResponse[UserOut])
async def admin_get_user(
    user_id: int,
    request: Request,
    settings: Settings = Depends(get_settings),
    db: Session = Depends(get_db),
    current_admin: User = Depends(require_admin),
) -> APIResponse[UserOut]:
    """Fetch a single platform user by ID (Admin only)."""
    start = time.perf_counter()
    request_id = getattr(request.state, "request_id", "") or get_request_id()
    user = get_user_by_id(db, user_id)
    duration_ms = round((time.perf_counter() - start) * 1000.0, 2)

    return APIResponse[UserOut](
        request_id=request_id,
        service="platform-auth",
        api_version=settings.api_version,
        status="success",
        data=UserOut.model_validate(user),
        errors=[],
        metadata={"duration_ms": duration_ms},
    )


@router.patch("/{user_id}/status", response_model=APIResponse[UserOut])
async def admin_update_user_status(
    user_id: int,
    payload: UserStatusUpdateRequest,
    request: Request,
    settings: Settings = Depends(get_settings),
    db: Session = Depends(get_db),
    current_admin: User = Depends(require_admin),
) -> APIResponse[UserOut]:
    """Activate or deactivate a platform user account (Admin only)."""
    start = time.perf_counter()
    request_id = getattr(request.state, "request_id", "") or get_request_id()
    updated = update_user_status(
        db,
        user_id=user_id,
        is_active=payload.is_active,
        actor_id=current_admin.id,
        request_id=request_id,
    )
    duration_ms = round((time.perf_counter() - start) * 1000.0, 2)

    return APIResponse[UserOut](
        request_id=request_id,
        service="platform-auth",
        api_version=settings.api_version,
        status="success",
        data=UserOut.model_validate(updated),
        errors=[],
        metadata={"duration_ms": duration_ms},
    )
