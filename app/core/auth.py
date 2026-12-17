"""Centralized FastAPI authentication and role-based access control dependencies."""

from collections.abc import Callable

from fastapi import Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.security import (
    AuthenticationError,
    AuthorizationError,
    UserRole,
    decode_access_token,
)
from app.db.models import User
from app.db.session import DatabaseOperationError, get_db

bearer_scheme = HTTPBearer(auto_error=False)


def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    settings: Settings = Depends(get_settings),
    db: Session = Depends(get_db),
) -> User:
    """Authenticate Bearer JWT, load the active User record, and reject inactive/invalid tokens."""
    if credentials is None or credentials.scheme.lower() != "bearer" or not credentials.credentials:
        raise AuthenticationError(
            code="AUTHENTICATION_REQUIRED",
            message="Authentication credentials were not provided.",
        )

    payload = decode_access_token(credentials.credentials, settings)

    try:
        user = db.scalar(
            select(User).where(
                User.id == payload.uid,
                User.username == payload.sub,
            )
        )
    except SQLAlchemyError as exc:
        raise DatabaseOperationError() from exc

    if user is None:
        raise AuthenticationError(
            code="INVALID_TOKEN",
            message="Invalid authentication credentials.",
        )
    if not user.is_active:
        raise AuthenticationError(
            code="INACTIVE_USER",
            message="User account is inactive.",
        )
    if user.role != payload.role:
        raise AuthenticationError(
            code="INVALID_TOKEN",
            message="Token role claim no longer matches active user record.",
        )
    return user


def require_roles(*allowed_roles: UserRole) -> Callable[[User], User]:
    """Dependency factory enforcing that current_user has one of allowed_roles."""

    def _role_guard(current_user: User = Depends(get_current_user)) -> User:
        if current_user.role not in allowed_roles:
            raise AuthorizationError()
        return current_user

    return _role_guard


require_admin = require_roles("admin")
require_operator_or_admin = require_roles("operator", "admin")
require_any_authenticated = require_roles("admin", "operator", "viewer")
