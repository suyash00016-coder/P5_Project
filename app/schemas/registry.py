"""Pydantic contracts for the database-backed Service Registry API."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict


class ServiceRegistryOut(BaseModel):
    """Public view of a registered downstream AI service (never includes credentials)."""

    model_config = ConfigDict(from_attributes=True, extra="forbid")

    id: int
    service_name: str
    base_url: str
    api_version: str
    enabled: bool
    mode: Literal["mock", "real"]
    health_endpoint: str
    created_at: datetime
    updated_at: datetime


class ServiceListData(BaseModel):
    """Payload returned by GET /api/v1/services."""

    model_config = ConfigDict(extra="forbid")

    services: list[ServiceRegistryOut]
    total: int


class ServiceModeUpdateRequest(BaseModel):
    """Authenticated Admin payload to select mock or real execution mode."""

    model_config = ConfigDict(extra="forbid")

    mode: Literal["mock", "real"]
