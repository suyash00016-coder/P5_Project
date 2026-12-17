"""User management, authentication, and audit query services."""

from datetime import datetime, timezone

from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.security import (
    AuthenticationError,
    UserRole,
    hash_password,
    verify_password,
)
from app.db.models import AuditEvent, User
from app.db.session import DatabaseOperationError


class UserServiceError(Exception):
    """Base error for administrative user management operations."""

    def __init__(self, *, code: str, message: str, http_status: int) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.http_status = http_status


class DuplicateUserError(UserServiceError):
    """Raised when username or email already exists."""

    def __init__(self, detail: str = "Username or email already exists.") -> None:
        super().__init__(code="DUPLICATE_USER", message=detail, http_status=409)


class UserNotFoundError(UserServiceError):
    """Raised when a target user ID does not exist."""

    def __init__(self, user_id: int) -> None:
        super().__init__(
            code="USER_NOT_FOUND",
            message=f"User '{user_id}' was not found.",
            http_status=404,
        )


class SelfDeactivationError(UserServiceError):
    """Raised when an administrator attempts to deactivate their own account."""

    def __init__(self) -> None:
        super().__init__(
            code="SELF_DEACTIVATION_FORBIDDEN",
            message="Administrators cannot deactivate their own active account.",
            http_status=422,
        )


def authenticate_user(
    session: Session,
    *,
    username: str,
    password: str,
    request_id: str,
) -> User:
    """Validate credentials and active status, recording an audit event."""
    now = datetime.now(timezone.utc)
    try:
        user = session.scalar(select(User).where(User.username == username))
    except SQLAlchemyError as exc:
        raise DatabaseOperationError() from exc

    if user is None or not verify_password(password, user.password_hash):
        try:
            session.add(
                AuditEvent(
                    actor_id=user.id if user is not None else None,
                    action="AUTH_LOGIN",
                    target=username[:128],
                    outcome="FAILED",
                    timestamp=now,
                    request_id=request_id,
                    run_id=None,
                )
            )
            session.commit()
        except SQLAlchemyError:
            session.rollback()
        raise AuthenticationError(
            code="INVALID_CREDENTIALS",
            message="Invalid username or password.",
        )

    if not user.is_active:
        try:
            session.add(
                AuditEvent(
                    actor_id=user.id,
                    action="AUTH_LOGIN",
                    target=user.username,
                    outcome="BLOCKED",
                    timestamp=now,
                    request_id=request_id,
                    run_id=None,
                )
            )
            session.commit()
        except SQLAlchemyError:
            session.rollback()
        raise AuthenticationError(
            code="INACTIVE_USER",
            message="User account is inactive.",
        )

    try:
        session.add(
            AuditEvent(
                actor_id=user.id,
                action="AUTH_LOGIN",
                target=user.username,
                outcome="SUCCESS",
                timestamp=now,
                request_id=request_id,
                run_id=None,
            )
        )
        session.commit()
    except SQLAlchemyError as exc:
        session.rollback()
        raise DatabaseOperationError() from exc

    return user


def create_user(
    session: Session,
    *,
    username: str,
    email: str,
    password: str,
    role: UserRole,
    is_active: bool = True,
    actor_id: int | None = None,
    request_id: str = "system",
    audit_action: str = "USER_CREATE",
) -> User:
    """Create a new user with an Argon2id password hash and emit an audit event."""
    normalized_email = email.strip().lower()
    now = datetime.now(timezone.utc)

    try:
        existing = session.scalar(
            select(User).where(
                or_(User.username == username, User.email == normalized_email)
            )
        )
        if existing is not None:
            raise DuplicateUserError()

        user = User(
            username=username,
            email=normalized_email,
            password_hash=hash_password(password),
            role=role,
            is_active=is_active,
            created_at=now,
            updated_at=now,
        )
        session.add(user)
        session.flush()
        session.add(
            AuditEvent(
                actor_id=actor_id,
                action=audit_action,
                target=user.username,
                outcome="SUCCESS",
                timestamp=now,
                request_id=request_id,
                run_id=None,
            )
        )
        session.commit()
        session.refresh(user)
        return user
    except DuplicateUserError:
        session.rollback()
        raise
    except IntegrityError as exc:
        session.rollback()
        raise DuplicateUserError() from exc
    except SQLAlchemyError as exc:
        session.rollback()
        raise DatabaseOperationError() from exc


def list_users(session: Session) -> list[User]:
    """Return all users ordered by ID."""
    try:
        stmt = select(User).order_by(User.id.asc())
        return list(session.scalars(stmt).all())
    except SQLAlchemyError as exc:
        raise DatabaseOperationError() from exc


def get_user_by_id(session: Session, user_id: int) -> User:
    """Return a single user by ID or raise UserNotFoundError."""
    try:
        user = session.scalar(select(User).where(User.id == user_id))
    except SQLAlchemyError as exc:
        raise DatabaseOperationError() from exc
    if user is None:
        raise UserNotFoundError(user_id)
    return user


def update_user_status(
    session: Session,
    *,
    user_id: int,
    is_active: bool,
    actor_id: int,
    request_id: str,
) -> User:
    """Activate or deactivate a user account and emit an audit event."""
    user = get_user_by_id(session, user_id)
    if user.id == actor_id and not is_active:
        raise SelfDeactivationError()

    now = datetime.now(timezone.utc)
    user.is_active = is_active
    user.updated_at = now
    action = "USER_ACTIVATE" if is_active else "USER_DEACTIVATE"

    try:
        session.add(
            AuditEvent(
                actor_id=actor_id,
                action=action,
                target=user.username,
                outcome="SUCCESS",
                timestamp=now,
                request_id=request_id,
                run_id=None,
            )
        )
        session.commit()
        session.refresh(user)
        return user
    except SQLAlchemyError as exc:
        session.rollback()
        raise DatabaseOperationError() from exc


def list_audit_events(
    session: Session,
    *,
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[AuditEvent], int]:
    """Return persisted audit events ordered newest-first alongside total count."""
    try:
        total = session.scalar(select(func.count()).select_from(AuditEvent)) or 0
        stmt = (
            select(AuditEvent)
            .order_by(AuditEvent.timestamp.desc(), AuditEvent.id.desc())
            .offset(offset)
            .limit(limit)
        )
        events = list(session.scalars(stmt).all())
        return events, int(total)
    except SQLAlchemyError as exc:
        raise DatabaseOperationError() from exc
