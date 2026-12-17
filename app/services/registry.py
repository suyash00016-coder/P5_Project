"""Database-backed Service Registry management and validation."""

import re
from datetime import datetime, timezone
from typing import Literal

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from app.db.models import AuditEvent, ServiceRegistry
from app.db.session import DatabaseOperationError

_SERVICE_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,62}[a-z0-9]$")
_VALID_MODES = {"mock", "real"}


class ServiceRegistryError(Exception):
    """Base error for Service Registry operations."""

    def __init__(self, *, code: str, message: str, http_status: int) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.http_status = http_status


class DuplicateServiceError(ServiceRegistryError):
    """Raised when attempting to register an already registered service name."""

    def __init__(self, service_name: str) -> None:
        super().__init__(
            code="DUPLICATE_SERVICE",
            message=f"Service '{service_name}' is already registered.",
            http_status=409,
        )


class ServiceNotFoundError(ServiceRegistryError):
    """Raised when a requested service is not present in the registry."""

    def __init__(self, service_name: str) -> None:
        super().__init__(
            code="SERVICE_NOT_FOUND",
            message=f"Service '{service_name}' is not registered.",
            http_status=404,
        )


class InvalidServiceConfigError(ServiceRegistryError):
    """Raised when service registration or update inputs fail validation."""

    def __init__(self, message: str) -> None:
        super().__init__(
            code="INVALID_SERVICE_CONFIG",
            message=message,
            http_status=422,
        )


class ServiceDisabledError(ServiceRegistryError):
    """Raised when an invocation targets a disabled registered service."""

    def __init__(self, service_name: str, mode: Literal["mock", "real"]) -> None:
        super().__init__(
            code="SERVICE_DISABLED",
            message=f"Service '{service_name}' is currently disabled in the registry.",
            http_status=503,
        )
        self.service_name = service_name
        self.mode = mode


def _validate_service_fields(
    *,
    service_name: str | None = None,
    base_url: str | None = None,
    api_version: str | None = None,
    mode: str | None = None,
    health_endpoint: str | None = None,
) -> None:
    if service_name is not None and not _SERVICE_NAME_RE.match(service_name):
        raise InvalidServiceConfigError(
            "service_name must be 3-64 lowercase alphanumeric or hyphen characters."
        )
    if base_url is not None:
        if not (base_url.startswith("http://") or base_url.startswith("https://")):
            raise InvalidServiceConfigError("base_url must start with http:// or https://.")
        if "@" in base_url:
            raise InvalidServiceConfigError("base_url must not embed credentials.")
    if api_version is not None and not api_version.strip():
        raise InvalidServiceConfigError("api_version must not be empty.")
    if mode is not None and mode not in _VALID_MODES:
        raise InvalidServiceConfigError("mode must be either 'mock' or 'real'.")
    if health_endpoint is not None and not health_endpoint.startswith("/"):
        raise InvalidServiceConfigError("health_endpoint must start with '/'.")


def register_service(
    session: Session,
    *,
    service_name: str,
    base_url: str,
    api_version: str = "v1",
    enabled: bool = True,
    mode: str = "mock",
    health_endpoint: str = "/health",
    request_id: str = "system",
) -> ServiceRegistry:
    """Register a new AI service while rejecting duplicates and invalid configs."""
    _validate_service_fields(
        service_name=service_name,
        base_url=base_url,
        api_version=api_version,
        mode=mode,
        health_endpoint=health_endpoint,
    )

    try:
        existing = session.scalar(
            select(ServiceRegistry).where(ServiceRegistry.service_name == service_name)
        )
        if existing is not None:
            raise DuplicateServiceError(service_name)

        now = datetime.now(timezone.utc)
        record = ServiceRegistry(
            service_name=service_name,
            base_url=base_url.rstrip("/"),
            api_version=api_version.strip(),
            enabled=enabled,
            mode=mode,
            health_endpoint=health_endpoint,
            created_at=now,
            updated_at=now,
        )
        session.add(record)
        session.add(
            AuditEvent(
                action="SERVICE_REGISTER",
                target=service_name,
                outcome="SUCCESS",
                timestamp=now,
                request_id=request_id,
                run_id=None,
            )
        )
        session.commit()
        session.refresh(record)
        return record
    except DuplicateServiceError:
        session.rollback()
        raise
    except IntegrityError as exc:
        session.rollback()
        raise DuplicateServiceError(service_name) from exc
    except SQLAlchemyError as exc:
        session.rollback()
        raise DatabaseOperationError() from exc


def list_services(session: Session) -> list[ServiceRegistry]:
    """Return all registered AI services ordered by ID."""
    try:
        stmt = select(ServiceRegistry).order_by(ServiceRegistry.id.asc())
        return list(session.scalars(stmt).all())
    except SQLAlchemyError as exc:
        raise DatabaseOperationError() from exc


def get_service(session: Session, service_name: str) -> ServiceRegistry:
    """Fetch a registered service by name or raise ServiceNotFoundError."""
    try:
        record = session.scalar(
            select(ServiceRegistry).where(ServiceRegistry.service_name == service_name)
        )
    except SQLAlchemyError as exc:
        raise DatabaseOperationError() from exc

    if record is None:
        raise ServiceNotFoundError(service_name)
    return record


def update_service_config(
    session: Session,
    service_name: str,
    *,
    base_url: str | None = None,
    api_version: str | None = None,
    enabled: bool | None = None,
    mode: str | None = None,
    health_endpoint: str | None = None,
    request_id: str = "system",
    actor_id: int | None = None,
) -> ServiceRegistry:
    """Controlled internal helper to update service configuration and audit the change."""
    _validate_service_fields(
        base_url=base_url,
        api_version=api_version,
        mode=mode,
        health_endpoint=health_endpoint,
    )

    record = get_service(session, service_name)
    now = datetime.now(timezone.utc)
    if base_url is not None:
        record.base_url = base_url.rstrip("/")
    if api_version is not None:
        record.api_version = api_version.strip()
    if enabled is not None:
        record.enabled = enabled
    if mode is not None:
        record.mode = mode
    if health_endpoint is not None:
        record.health_endpoint = health_endpoint
    record.updated_at = now

    action = "SERVICE_CONFIG_UPDATE"
    if enabled is True and base_url is None and mode is None and health_endpoint is None:
        action = "SERVICE_ENABLE"
    elif enabled is False and base_url is None and mode is None and health_endpoint is None:
        action = "SERVICE_DISABLE"
    elif mode is not None and enabled is None and health_endpoint is None and api_version is None:
        action = "SERVICE_MODE_UPDATE"

    try:
        session.add(
            AuditEvent(
                actor_id=actor_id,
                action=action,
                target=service_name,
                outcome="SUCCESS",
                timestamp=now,
                request_id=request_id,
                run_id=None,
            )
        )
        session.commit()
        session.refresh(record)
        return record
    except SQLAlchemyError as exc:
        session.rollback()
        raise DatabaseOperationError() from exc


def set_service_mode(
    session: Session,
    service_name: str,
    *,
    mode: Literal["mock", "real"],
    base_url: str,
    request_id: str = "system",
    actor_id: int | None = None,
) -> ServiceRegistry:
    """Persist mock/real mode and its mapped base_url in PostgreSQL with an audit event."""
    return update_service_config(
        session,
        service_name,
        base_url=base_url,
        mode=mode,
        request_id=request_id,
        actor_id=actor_id,
    )


def set_service_enabled(
    session: Session,
    service_name: str,
    *,
    enabled: bool,
    request_id: str = "system",
) -> ServiceRegistry:
    """Enable or disable a registered service via controlled internal state change."""
    return update_service_config(
        session,
        service_name,
        enabled=enabled,
        request_id=request_id,
    )


def require_enabled_service(session: Session, service_name: str) -> ServiceRegistry:
    """Return service configuration if registered and enabled; otherwise raise."""
    record = get_service(session, service_name)
    if not record.enabled:
        mode: Literal["mock", "real"] = "real" if record.mode == "real" else "mock"
        raise ServiceDisabledError(service_name, mode)
    return record
