"""API v1 router aggregation."""

from fastapi import APIRouter

from app.api.v1.audit import router as audit_router
from app.api.v1.auth import router as auth_router
from app.api.v1.documents import router as documents_router
from app.api.v1.health import router as health_router
from app.api.v1.lifecycle import router as lifecycle_router
from app.api.v1.orchestrator import router as orchestrator_router
from app.api.v1.risk import router as risk_router
from app.api.v1.runs import router as runs_router
from app.api.v1.services import router as services_router
from app.api.v1.users import router as users_router
from app.api.v1.voice import router as voice_router
from app.api.v1.workflows import router as workflows_router

api_v1_router = APIRouter(prefix="/api/v1")
api_v1_router.include_router(health_router)
api_v1_router.include_router(auth_router)
api_v1_router.include_router(users_router)
api_v1_router.include_router(audit_router)
api_v1_router.include_router(services_router)
api_v1_router.include_router(lifecycle_router)
api_v1_router.include_router(runs_router)
api_v1_router.include_router(orchestrator_router)
api_v1_router.include_router(documents_router)
api_v1_router.include_router(risk_router)
api_v1_router.include_router(voice_router)
api_v1_router.include_router(workflows_router)
