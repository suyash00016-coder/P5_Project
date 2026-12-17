"""Admin-only audit event inspection endpoint (v1)."""

import time

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.orm import Session

from app.core.auth import require_admin
from app.core.config import Settings, get_settings
from app.db.models import User
from app.db.session import get_db
from app.observability.request_id import get_request_id
from app.schemas.audit import AuditEventListData, AuditEventOut
from app.schemas.common import APIResponse
from app.services.user_service import list_audit_events

router = APIRouter(prefix="/audit-events", tags=["audit"])


@router.get("", response_model=APIResponse[AuditEventListData])
async def get_audit_events(
    request: Request,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    settings: Settings = Depends(get_settings),
    db: Session = Depends(get_db),
    current_admin: User = Depends(require_admin),
) -> APIResponse[AuditEventListData]:
    """Return persisted audit events ordered newest-first (Admin only)."""
    start = time.perf_counter()
    request_id = getattr(request.state, "request_id", "") or get_request_id()
    events, total = list_audit_events(db, limit=limit, offset=offset)
    event_items = [AuditEventOut.model_validate(item) for item in events]
    duration_ms = round((time.perf_counter() - start) * 1000.0, 2)

    return APIResponse[AuditEventListData](
        request_id=request_id,
        service="platform-audit",
        api_version=settings.api_version,
        status="success",
        data=AuditEventListData(
            events=event_items,
            total=total,
            limit=limit,
            offset=offset,
        ),
        errors=[],
        metadata={"duration_ms": duration_ms, "source": "postgresql"},
    )
