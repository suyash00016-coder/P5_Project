"""Structured exceptions for Phase 6B service lifecycle management."""


class LifecycleError(Exception):
    """Base error raised by the ServiceLifecycleManager without leaking secrets or paths."""

    def __init__(
        self,
        *,
        code: str,
        message: str,
        http_status: int,
        retryable: bool = False,
        service_name: str = "platform-lifecycle",
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.http_status = http_status
        self.retryable = retryable
        self.service_name = service_name


class LifecycleServiceNotConfiguredError(LifecycleError):
    """Raised when a service is not in the allowlisted lifecycle catalog."""

    def __init__(self, service_name: str) -> None:
        super().__init__(
            code="LIFECYCLE_SERVICE_NOT_CONFIGURED",
            message=f"Service '{service_name}' is not configured for lifecycle management.",
            http_status=404,
            retryable=False,
            service_name=service_name,
        )


class LifecycleConfigurationError(LifecycleError):
    """Raised when lifecycle configuration or runtime worker constraints are invalid."""

    def __init__(self, message: str, *, service_name: str = "platform-lifecycle") -> None:
        super().__init__(
            code="LIFECYCLE_CONFIGURATION_ERROR",
            message=message,
            http_status=500,
            retryable=False,
            service_name=service_name,
        )


class LifecyclePortConflictError(LifecycleError):
    """Raised when a service port is already occupied by an unmanaged external process."""

    def __init__(self, service_name: str, port: int) -> None:
        super().__init__(
            code="LIFECYCLE_PORT_CONFLICT",
            message=(
                f"Cannot start '{service_name}': port {port} is already occupied by an "
                "unmanaged process."
            ),
            http_status=409,
            retryable=False,
            service_name=service_name,
        )


class LifecycleStartupError(LifecycleError):
    """Raised when a managed service fails to start or pass health checks before timeout."""

    def __init__(
        self,
        service_name: str,
        message: str,
        *,
        retryable: bool = True,
    ) -> None:
        super().__init__(
            code="LIFECYCLE_STARTUP_FAILED",
            message=message,
            http_status=503,
            retryable=retryable,
            service_name=service_name,
        )


class LifecycleNotManagedError(LifecycleError):
    """Raised when attempting to stop a process that was not started by this platform instance."""

    def __init__(self, service_name: str, port: int) -> None:
        super().__init__(
            code="LIFECYCLE_NOT_MANAGED",
            message=(
                f"Service '{service_name}' on port {port} is not managed by this platform "
                "instance and will not be terminated."
            ),
            http_status=409,
            retryable=False,
            service_name=service_name,
        )
