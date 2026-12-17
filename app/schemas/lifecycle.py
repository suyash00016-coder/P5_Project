"""Pydantic schemas for Phase 6B service lifecycle diagnostics and control APIs."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict


class LifecycleServiceStatusOut(BaseModel):
    """Safe lifecycle status representation without executable paths or environment secrets."""

    model_config = ConfigDict(extra="forbid", from_attributes=True)

    service_name: str
    state: Literal["STOPPED", "STARTING", "RUNNING", "UNAVAILABLE"]
    managed_by_platform: bool
    pid: int | None = None
    port: int
    base_url: str
    health_path: str
    started_at: datetime | None = None
    last_error: str | None = None
    registry_mode: str | None = None
    registry_enabled: bool | None = None


class LifecycleServiceListData(BaseModel):
    """List payload for all configured allowlisted services."""

    model_config = ConfigDict(extra="forbid")

    services: list[LifecycleServiceStatusOut]
    total_count: int
    single_worker_enforced: bool = True
