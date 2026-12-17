"""Phase 6B Service Lifecycle Manager package."""

from app.services.lifecycle.catalog import ALLOWLISTED_SERVICES, load_lifecycle_catalog
from app.services.lifecycle.exceptions import (
    LifecycleConfigurationError,
    LifecycleError,
    LifecycleNotManagedError,
    LifecyclePortConflictError,
    LifecycleServiceNotConfiguredError,
    LifecycleStartupError,
)
from app.services.lifecycle.manager import ServiceLifecycleManager
from app.services.lifecycle.models import (
    LifecycleState,
    ManagedProcess,
    ServiceLifecycleStatus,
    ServiceRuntimeSpec,
)

__all__ = [
    "ALLOWLISTED_SERVICES",
    "LifecycleConfigurationError",
    "LifecycleError",
    "LifecycleNotManagedError",
    "LifecyclePortConflictError",
    "LifecycleServiceNotConfiguredError",
    "LifecycleStartupError",
    "LifecycleState",
    "ManagedProcess",
    "ServiceLifecycleManager",
    "ServiceLifecycleStatus",
    "ServiceRuntimeSpec",
    "load_lifecycle_catalog",
]
