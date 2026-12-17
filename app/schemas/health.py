"""Pydantic contracts for platform and dependency health checks."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class DependencyHealth(BaseModel):
    """Health status for an integrated downstream service."""

    model_config = ConfigDict(extra="forbid")

    service_name: str = Field(..., min_length=1)
    status: Literal["healthy", "degraded", "unavailable"]
    mode: Literal["mock", "real"]
    latency_ms: float | None = Field(default=None, ge=0.0)
    error_code: str | None = Field(default=None)
    detail: str | None = Field(default=None)


class HealthData(BaseModel):
    """Platform health payload returned by GET /api/v1/health."""

    model_config = ConfigDict(extra="forbid")

    platform_status: Literal["healthy", "degraded"]
    environment: str
    dependencies: dict[str, DependencyHealth] = Field(default_factory=dict)
