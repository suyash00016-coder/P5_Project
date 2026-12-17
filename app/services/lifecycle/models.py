"""Data models for managed AI service runtime specs, process handles, and safe status views."""

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal

LifecycleState = Literal["STOPPED", "STARTING", "RUNNING", "UNAVAILABLE"]


@dataclass(frozen=True)
class ServiceRuntimeSpec:
    """Allowlisted runtime specification for one wrapped local AI service."""

    service_name: str
    python_executable: str
    working_directory: str
    module: str
    host: str
    port: int
    health_path: str
    startup_timeout_seconds: float
    poll_interval_seconds: float
    stop_timeout_seconds: float
    env: dict[str, str] = field(default_factory=dict)

    @property
    def base_url(self) -> str:
        """Canonical HTTP base URL for this local wrapped service."""
        return f"http://{self.host}:{self.port}"

    @property
    def health_url(self) -> str:
        """Full HTTP health endpoint URL for readiness polling."""
        return f"{self.base_url}{self.health_path}"


@dataclass
class ManagedProcess:
    """Tracks a child subprocess handle created and owned exclusively by this P5 instance."""

    spec: ServiceRuntimeSpec
    process: Any | None = None
    pid: int | None = None
    state: LifecycleState = "STOPPED"
    started_at: datetime | None = None
    last_error: str | None = None
    last_health_check_at: datetime | None = None


@dataclass(frozen=True)
class ServiceLifecycleStatus:
    """Safe, non-secret status projection exposed via lifecycle diagnostics APIs."""

    service_name: str
    state: LifecycleState
    managed_by_platform: bool
    pid: int | None
    port: int
    base_url: str
    health_path: str
    started_at: datetime | None
    last_error: str | None
    registry_mode: str | None = None
    registry_enabled: bool | None = None
