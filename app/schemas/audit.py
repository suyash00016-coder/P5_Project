"""Pydantic contracts for audit event inspection."""

from datetime import datetime

from pydantic import BaseModel, ConfigDict


class AuditEventOut(BaseModel):
    """Serialized audit event record."""

    model_config = ConfigDict(from_attributes=True, extra="forbid")

    id: int
    actor_id: int | None = None
    action: str
    target: str
    outcome: str
    timestamp: datetime
    request_id: str
    run_id: str | None = None


class AuditEventListData(BaseModel):
    """Paginated payload returned by GET /api/v1/audit-events."""

    model_config = ConfigDict(extra="forbid")

    events: list[AuditEventOut]
    total: int
    limit: int
    offset: int
