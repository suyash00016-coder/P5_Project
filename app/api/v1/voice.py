"""Multilingual Voice AI route (v1)."""

from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from app.adapters.voice_ai import VoiceAIAdapter
from app.api.v1.deps import get_voice_ai_adapter
from app.api.v1.execution import execute_persisted_service_call
from app.core.auth import require_operator_or_admin
from app.core.config import Settings, get_settings
from app.db.models import User
from app.db.session import get_db
from app.observability.request_id import get_request_id
from app.schemas.common import APIResponse
from app.schemas.voice import VoiceAssistData, VoiceAssistRequest

router = APIRouter(prefix="/voice", tags=["voice"])


@router.post("/assist", response_model=APIResponse[VoiceAssistData])
async def assist_voice(
    payload: VoiceAssistRequest,
    request: Request,
    settings: Settings = Depends(get_settings),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_operator_or_admin),
    adapter: VoiceAIAdapter = Depends(get_voice_ai_adapter),
) -> APIResponse[VoiceAssistData]:
    """Route an explicit multilingual text/transcript request to the Voice AI adapter."""
    request_id = getattr(request.state, "request_id", "") or get_request_id()
    voice_data, duration_ms, run_id = await execute_persisted_service_call(
        db=db,
        request_id=request_id,
        service_name="voice-ai",
        step_name="assist_multilingual_query",
        invoke_fn=lambda: adapter.assist(payload, request_id),
        summary_fn=lambda res: (
            f"session_id={res.session_id} language={res.language} "
            f"intent={res.intent_detected} mode={res.service_mode}"
        ),
        actor_id=current_user.id,
        lifecycle_manager=getattr(request.app.state, "lifecycle_manager", None),
    )

    return APIResponse[VoiceAssistData](
        request_id=request_id,
        service="voice-ai",
        api_version=settings.api_version,
        status="success",
        data=voice_data,
        errors=[],
        metadata={
            "run_id": run_id,
            "duration_ms": duration_ms,
            "mode": voice_data.service_mode,
            "synthetic": voice_data.synthetic_data,
            "language": voice_data.language,
        },
    )
