"""Explainable Credit Risk route (v1)."""

from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from app.adapters.risk_ai import RiskAIAdapter
from app.api.v1.deps import get_risk_ai_adapter
from app.api.v1.execution import execute_persisted_service_call
from app.core.auth import require_operator_or_admin
from app.core.config import Settings, get_settings
from app.db.models import User
from app.db.session import get_db
from app.observability.request_id import get_request_id
from app.schemas.common import APIResponse
from app.schemas.risk import RiskEvaluateData, RiskEvaluateRequest

router = APIRouter(prefix="/risk", tags=["risk"])


@router.post("/evaluate", response_model=APIResponse[RiskEvaluateData])
async def evaluate_risk(
    payload: RiskEvaluateRequest,
    request: Request,
    settings: Settings = Depends(get_settings),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_operator_or_admin),
    adapter: RiskAIAdapter = Depends(get_risk_ai_adapter),
) -> APIResponse[RiskEvaluateData]:
    """Route a synthetic credit-risk evaluation request to the Risk AI adapter."""
    request_id = getattr(request.state, "request_id", "") or get_request_id()
    risk_data, duration_ms, run_id = await execute_persisted_service_call(
        db=db,
        request_id=request_id,
        service_name="risk-ai",
        step_name="evaluate_educational_risk",
        invoke_fn=lambda: adapter.evaluate(payload, request_id),
        summary_fn=lambda res: (
            f"case_id={res.case_id} score={res.educational_risk_score} "
            f"category={res.risk_category} mode={res.service_mode}"
        ),
        actor_id=current_user.id,
        lifecycle_manager=getattr(request.app.state, "lifecycle_manager", None),
    )

    return APIResponse[RiskEvaluateData](
        request_id=request_id,
        service="risk-ai",
        api_version=settings.api_version,
        status="success",
        data=risk_data,
        errors=[],
        metadata={
            "run_id": run_id,
            "duration_ms": duration_ms,
            "mode": risk_data.service_mode,
            "synthetic": risk_data.synthetic_data,
            "educational_only": True,
        },
    )
