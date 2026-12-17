"""Document Intelligence routes (v1): JSON extraction and hardened multipart upload."""

from fastapi import APIRouter, Depends, File, Form, Request, UploadFile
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
from app.schemas.document import DocumentExtractData, DocumentExtractRequest, DocumentType
from app.services.document_upload import prepare_uploaded_document

router = APIRouter(prefix="/documents", tags=["documents"])


def _build_extract_response(
    *,
    request_id: str,
    settings: Settings,
    extracted_data: DocumentExtractData,
    duration_ms: float,
    run_id: str,
    extra_meta: dict[str, object] | None = None,
) -> APIResponse[DocumentExtractData]:
    metadata: dict[str, object] = {
        "run_id": run_id,
        "duration_ms": duration_ms,
        "mode": extracted_data.service_mode,
        "synthetic": extracted_data.synthetic_data,
    }
    if extra_meta:
        metadata.update(extra_meta)
    return APIResponse[DocumentExtractData](
        request_id=request_id,
        service="document-intelligence",
        api_version=settings.api_version,
        status="success",
        data=extracted_data,
        errors=[],
        metadata=metadata,
    )


@router.post("/extract", response_model=APIResponse[DocumentExtractData])
async def extract_document(
    payload: DocumentExtractRequest,
    request: Request,
    settings: Settings = Depends(get_settings),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_operator_or_admin),
    adapter: DocumentAIAdapter = Depends(get_document_ai_adapter),
) -> APIResponse[DocumentExtractData]:
    """Route a synthetic document extraction JSON request to the Document AI adapter."""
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
    return _build_extract_response(
        request_id=request_id,
        settings=settings,
        extracted_data=extracted_data,
        duration_ms=duration_ms,
        run_id=run_id,
    )


@router.post("/upload", response_model=APIResponse[DocumentExtractData])
async def upload_and_extract_document(
    request: Request,
    file: UploadFile = File(...),
    document_type: DocumentType = Form(...),
    document_id: str | None = Form(default=None),
    settings: Settings = Depends(get_settings),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_operator_or_admin),
    adapter: DocumentAIAdapter = Depends(get_document_ai_adapter),
) -> APIResponse[DocumentExtractData]:
    """Accept a multipart synthetic document upload, validate signature/size, and extract."""
    request_id = getattr(request.state, "request_id", "") or get_request_id()
    prepared = await prepare_uploaded_document(
        upload=file,
        document_id=document_id,
        max_bytes=settings.document_upload_max_bytes,
    )
    extracted_data, duration_ms, run_id = await execute_persisted_service_call(
        db=db,
        request_id=request_id,
        service_name="document-intelligence",
        step_name="extract_uploaded_document",
        invoke_fn=lambda: adapter.extract_uploaded(
            document_id=prepared.document_id,
            document_type=document_type,
            filename=prepared.filename,
            content_type=prepared.content_type,
            content_payload=prepared.content_payload,
            request_id=request_id,
        ),
        summary_fn=lambda res: (
            f"document_id={res.document_id} type={res.document_type} "
            f"upload_bytes={prepared.byte_size} mode={res.service_mode}"
        ),
        actor_id=current_user.id,
        lifecycle_manager=getattr(request.app.state, "lifecycle_manager", None),
    )
    return _build_extract_response(
        request_id=request_id,
        settings=settings,
        extracted_data=extracted_data,
        duration_ms=duration_ms,
        run_id=run_id,
        extra_meta={
            "upload_bytes": prepared.byte_size,
            "content_type": prepared.content_type,
        },
    )
