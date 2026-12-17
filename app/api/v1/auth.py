"""Authentication endpoints (v1)."""

import time

from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from app.core.auth import get_current_user
from app.core.config import Settings, get_settings
from app.core.security import UserRole, create_access_token
from app.db.models import User
from app.db.session import get_db
from app.observability.request_id import get_request_id
from app.schemas.auth import LoginRequest, TokenData, UserOut
from app.schemas.common import APIResponse
from app.services.user_service import authenticate_user

router = APIRouter(prefix="/auth", tags=["auth"])


@router.post("/login", response_model=APIResponse[TokenData])
async def login(
    payload: LoginRequest,
    request: Request,
    settings: Settings = Depends(get_settings),
    db: Session = Depends(get_db),
) -> APIResponse[TokenData]:
    """Authenticate username/password and issue a signed JWT access token."""
    start = time.perf_counter()
    request_id = getattr(request.state, "request_id", "") or get_request_id()
    user = authenticate_user(
        db,
        username=payload.username,
        password=payload.password,
        request_id=request_id,
    )
    role: UserRole = user.role  # validated by DB constraint
    token, expires_in = create_access_token(
        user_id=user.id,
        username=user.username,
        role=role,
        settings=settings,
    )
    duration_ms = round((time.perf_counter() - start) * 1000.0, 2)

    return APIResponse[TokenData](
        request_id=request_id,
        service="platform-auth",
        api_version=settings.api_version,
        status="success",
        data=TokenData(
            access_token=token,
            token_type="bearer",
            expires_in=expires_in,
            user=UserOut.model_validate(user),
        ),
        errors=[],
        metadata={"duration_ms": duration_ms},
    )


@router.get("/me", response_model=APIResponse[UserOut])
async def get_me(
    request: Request,
    settings: Settings = Depends(get_settings),
    current_user: User = Depends(get_current_user),
) -> APIResponse[UserOut]:
    """Return the currently authenticated user's profile without sensitive fields."""
    request_id = getattr(request.state, "request_id", "") or get_request_id()
    return APIResponse[UserOut](
        request_id=request_id,
        service="platform-auth",
        api_version=settings.api_version,
        status="success",
        data=UserOut.model_validate(current_user),
        errors=[],
        metadata={},
    )
