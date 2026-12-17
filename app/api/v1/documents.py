"""Document Intelligence route (v1)."""

from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from app.adapters.document_ai import DocumentAIAdapter
from app.api.v1.deps import get_document_ai_adapter
from app.api.v1.execution import execute_persisted_service_call
from app.core.auth import require_operator_or_admin
from app.core.config import Settings, get_settings
from app.db.models import User
from app.db.session import get_db
from app.observability.request_id import get_request_id
from app.schemas.common import APIResponse
from app.schemas.document import DocumentExtractData, DocumentExtractRequest

router = APIRouter(prefix="/documents", tags=["documents"])


@router.post("/extract", response_model=APIResponse[DocumentExtractData])
async def extract_document(
    payload: DocumentExtractRequest,
    request: Request,
    settings: Settings = Depends(get_settings),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_operator_or_admin),
    adapter: DocumentAIAdapter = Depends(get_document_ai_adapter),
) -> APIResponse[DocumentExtractData]:
    """Route a synthetic document extraction request to the Document AI adapter."""
    request_id = getattr(request.state, "request_id", "") or get_request_id()
    extracted_data, duration_ms, run_id = await execute_persisted_service_call(
        db=db,
        request_id=request_id,
        service_name="document-intelligence",
        step_name="extract_synthetic_document",
        invoke_fn=lambda: adapter.extract(payload, request_id),
        summary_fn=lambda res: (
            f"document_id={res.document_id} type={res.document_type} "
            f"fields={len(res.extracted_fields)} mode={res.service_mode}"
        ),
        actor_id=current_user.id,
        lifecycle_manager=getattr(request.app.state, "lifecycle_manager", None),
    )

    return APIResponse[DocumentExtractData](
        request_id=request_id,
        service="document-intelligence",
        api_version=settings.api_version,
        status="success",
        data=extracted_data,
        errors=[],
        metadata={
            "run_id": run_id,
            "duration_ms": duration_ms,
            "mode": extracted_data.service_mode,
            "synthetic": extracted_data.synthetic_data,
        },
    )
