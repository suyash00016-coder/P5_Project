"""Shared FastAPI dependencies for v1 routes backed by PostgreSQL Service Registry."""

from typing import Literal

from fastapi import Depends
from sqlalchemy.orm import Session

from app.adapters.agentic_workflow import AgenticWorkflowAdapter
from app.adapters.document_ai import DocumentAIAdapter
from app.adapters.risk_ai import RiskAIAdapter
from app.adapters.voice_ai import VoiceAIAdapter
from app.core.config import Settings, get_settings
from app.db.models import ServiceRegistry
from app.db.session import get_db
from app.services.registry import get_service


def _coerce_mode(raw_mode: str) -> Literal["mock", "real"]:
    return "real" if raw_mode == "real" else "mock"


def build_adapter_from_record(
    record: ServiceRegistry,
    settings: Settings,
):
    """Instantiate the appropriate adapter from a ServiceRegistry database record."""
    mode = _coerce_mode(record.mode)
    if record.service_name == "document-intelligence":
        return DocumentAIAdapter(
            settings=settings,
            base_url=record.base_url,
            mode=mode,
            health_path=record.health_endpoint,
        )
    if record.service_name == "risk-ai":
        return RiskAIAdapter(
            settings=settings,
            base_url=record.base_url,
            mode=mode,
            health_path=record.health_endpoint,
        )
    if record.service_name == "voice-ai":
        return VoiceAIAdapter(
            settings=settings,
            base_url=record.base_url,
            mode=mode,
            health_path=record.health_endpoint,
        )
    if record.service_name == "agentic-workflow":
        return AgenticWorkflowAdapter(
            settings=settings,
            base_url=record.base_url,
            mode=mode,
            health_path=record.health_endpoint,
        )
    raise ValueError(f"Unsupported registered service: {record.service_name}")


def get_document_ai_adapter(
    settings: Settings = Depends(get_settings),
    db: Session = Depends(get_db),
) -> DocumentAIAdapter:
    """Construct a DocumentAIAdapter configured from PostgreSQL Service Registry."""
    record = get_service(db, "document-intelligence")
    return DocumentAIAdapter(
        settings=settings,
        base_url=record.base_url,
        mode=_coerce_mode(record.mode),
        health_path=record.health_endpoint,
    )


def get_risk_ai_adapter(
    settings: Settings = Depends(get_settings),
    db: Session = Depends(get_db),
) -> RiskAIAdapter:
    """Construct a RiskAIAdapter configured from PostgreSQL Service Registry."""
    record = get_service(db, "risk-ai")
    return RiskAIAdapter(
        settings=settings,
        base_url=record.base_url,
        mode=_coerce_mode(record.mode),
        health_path=record.health_endpoint,
    )


def get_voice_ai_adapter(
    settings: Settings = Depends(get_settings),
    db: Session = Depends(get_db),
) -> VoiceAIAdapter:
    """Construct a VoiceAIAdapter configured from PostgreSQL Service Registry."""
    record = get_service(db, "voice-ai")
    return VoiceAIAdapter(
        settings=settings,
        base_url=record.base_url,
        mode=_coerce_mode(record.mode),
        health_path=record.health_endpoint,
    )


def get_agentic_workflow_adapter(
    settings: Settings = Depends(get_settings),
    db: Session = Depends(get_db),
) -> AgenticWorkflowAdapter:
    """Construct an AgenticWorkflowAdapter configured from PostgreSQL Service Registry."""
    record = get_service(db, "agentic-workflow")
    return AgenticWorkflowAdapter(
        settings=settings,
        base_url=record.base_url,
        mode=_coerce_mode(record.mode),
        health_path=record.health_endpoint,
    )
