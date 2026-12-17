"""FastAPI application entrypoint for Enterprise FinAI Integration Platform."""

from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.adapters.base import PlatformAdapterError
from app.api.v1 import api_v1_router
from app.core.config import Settings, get_settings
from app.core.security import (
    AuthConfigurationError,
    AuthenticationError,
    AuthorizationError,
)
from app.db.init_db import init_database
from app.db.session import DatabaseManager, DatabaseOperationError
from app.observability import (
    REQUEST_ID_HEADER,
    RequestIDMiddleware,
    configure_logging,
    get_request_id,
    resolve_request_id,
)
from app.schemas.common import APIResponse, ErrorDetail
from app.services.document_upload import DocumentUploadError
from app.services.lifecycle import LifecycleError, ServiceLifecycleManager
from app.services.orchestrator import WorkflowOrchestrationError
from app.services.registry import ServiceDisabledError, ServiceRegistryError
from app.services.user_service import UserServiceError


def _extract_request_id(request: Request) -> str:
    state_id = getattr(request.state, "request_id", "")
    if state_id:
        return state_id
    ctx_id = get_request_id()
    if ctx_id:
        return ctx_id
    return resolve_request_id(request.headers.get(REQUEST_ID_HEADER))


def create_app(custom_settings: Settings | None = None) -> FastAPI:
    """Build and configure the FastAPI gateway application."""
    settings = custom_settings or get_settings()
    configure_logging(settings.log_level)

    db_manager = DatabaseManager(settings)
    lifecycle_manager = ServiceLifecycleManager(settings)

    @asynccontextmanager
    async def lifespan(application: FastAPI):
        active_manager: DatabaseManager | None = getattr(application.state, "db_manager", None)
        if active_manager is None:
            active_manager = DatabaseManager(settings)
            application.state.db_manager = active_manager
        if getattr(application.state, "lifecycle_manager", None) is None:
            application.state.lifecycle_manager = lifecycle_manager
        if settings.auto_init_db:
            init_database(active_manager, settings)
        try:
            yield
        finally:
            active_lifecycle: ServiceLifecycleManager | None = getattr(
                application.state, "lifecycle_manager", None
            )
            if active_lifecycle is not None:
                try:
                    with active_manager.session_scope() as session:
                        await active_lifecycle.stop_all(
                            db=session, request_id="lifecycle-shutdown"
                        )
                except Exception:  # noqa: BLE001
                    await active_lifecycle.stop_all(
                        db=None, request_id="lifecycle-shutdown"
                    )
            active_manager.dispose()

    application = FastAPI(
        title=settings.app_name,
        description=(
            "Educational synthetic-data integration platform connecting independent AI "
            "capabilities behind stable contracts, thin HTTPX adapters, and PostgreSQL persistence."
        ),
        version=settings.api_version,
        lifespan=lifespan,
    )
    application.state.db_manager = db_manager
    application.state.lifecycle_manager = lifecycle_manager

    if custom_settings is not None:
        application.dependency_overrides[get_settings] = lambda: custom_settings

    application.add_middleware(RequestIDMiddleware)
    application.include_router(api_v1_router)

    @application.exception_handler(PlatformAdapterError)
    async def handle_adapter_error(
        request: Request,
        exc: PlatformAdapterError,
    ) -> JSONResponse:
        request_id = _extract_request_id(request)
        metadata = {"retryable": exc.retryable, "mode": exc.mode}
        run_id = getattr(exc, "run_id", None)
        if run_id:
            metadata["run_id"] = run_id
        body = APIResponse[None](
            request_id=request_id,
            service=exc.service_name,
            api_version=settings.api_version,
            status="error",
            data=None,
            errors=[ErrorDetail(code=exc.code, message=exc.message)],
            metadata=metadata,
        )
        return JSONResponse(
            status_code=exc.http_status,
            content=body.model_dump(mode="json"),
            headers={REQUEST_ID_HEADER: request_id},
        )

    @application.exception_handler(ServiceRegistryError)
    async def handle_registry_error(
        request: Request,
        exc: ServiceRegistryError,
    ) -> JSONResponse:
        request_id = _extract_request_id(request)
        metadata: dict[str, object] = {"retryable": False}
        if isinstance(exc, ServiceDisabledError):
            metadata["mode"] = exc.mode
        run_id = getattr(exc, "run_id", None)
        if run_id:
            metadata["run_id"] = run_id
        service_name = getattr(exc, "service_name", "platform-gateway")
        body = APIResponse[None](
            request_id=request_id,
            service=service_name,
            api_version=settings.api_version,
            status="error",
            data=None,
            errors=[ErrorDetail(code=exc.code, message=exc.message)],
            metadata=metadata,
        )
        return JSONResponse(
            status_code=exc.http_status,
            content=body.model_dump(mode="json"),
            headers={REQUEST_ID_HEADER: request_id},
        )

    @application.exception_handler(AuthenticationError)
    async def handle_authentication_error(
        request: Request,
        exc: AuthenticationError,
    ) -> JSONResponse:
        request_id = _extract_request_id(request)
        body = APIResponse[None](
            request_id=request_id,
            service="platform-auth",
            api_version=settings.api_version,
            status="error",
            data=None,
            errors=[ErrorDetail(code=exc.code, message=exc.message)],
            metadata={"retryable": False},
        )
        return JSONResponse(
            status_code=exc.http_status,
            content=body.model_dump(mode="json"),
            headers={
                REQUEST_ID_HEADER: request_id,
                "WWW-Authenticate": "Bearer",
            },
        )

    @application.exception_handler(AuthorizationError)
    async def handle_authorization_error(
        request: Request,
        exc: AuthorizationError,
    ) -> JSONResponse:
        request_id = _extract_request_id(request)
        body = APIResponse[None](
            request_id=request_id,
            service="platform-auth",
            api_version=settings.api_version,
            status="error",
            data=None,
            errors=[ErrorDetail(code=exc.code, message=exc.message)],
            metadata={"retryable": False},
        )
        return JSONResponse(
            status_code=exc.http_status,
            content=body.model_dump(mode="json"),
            headers={REQUEST_ID_HEADER: request_id},
        )

    @application.exception_handler(AuthConfigurationError)
    async def handle_auth_config_error(
        request: Request,
        exc: AuthConfigurationError,
    ) -> JSONResponse:
        request_id = _extract_request_id(request)
        body = APIResponse[None](
            request_id=request_id,
            service="platform-auth",
            api_version=settings.api_version,
            status="error",
            data=None,
            errors=[ErrorDetail(code=exc.code, message=exc.message)],
            metadata={"retryable": False},
        )
        return JSONResponse(
            status_code=exc.http_status,
            content=body.model_dump(mode="json"),
            headers={REQUEST_ID_HEADER: request_id},
        )

    @application.exception_handler(UserServiceError)
    async def handle_user_service_error(
        request: Request,
        exc: UserServiceError,
    ) -> JSONResponse:
        request_id = _extract_request_id(request)
        body = APIResponse[None](
            request_id=request_id,
            service="platform-auth",
            api_version=settings.api_version,
            status="error",
            data=None,
            errors=[ErrorDetail(code=exc.code, message=exc.message)],
            metadata={"retryable": False},
        )
        return JSONResponse(
            status_code=exc.http_status,
            content=body.model_dump(mode="json"),
            headers={REQUEST_ID_HEADER: request_id},
        )

    @application.exception_handler(WorkflowOrchestrationError)
    async def handle_workflow_orchestration_error(
        request: Request,
        exc: WorkflowOrchestrationError,
    ) -> JSONResponse:
        request_id = _extract_request_id(request)
        metadata: dict[str, object] = {"retryable": exc.retryable}
        if exc.run_id:
            metadata["run_id"] = exc.run_id
        metadata.update(exc.extra_metadata)
        body = APIResponse[None](
            request_id=request_id,
            service="platform-orchestrator",
            api_version=settings.api_version,
            status="error",
            data=None,
            errors=[ErrorDetail(code=exc.code, message=exc.message)],
            metadata=metadata,
        )
        return JSONResponse(
            status_code=exc.http_status,
            content=body.model_dump(mode="json"),
            headers={REQUEST_ID_HEADER: request_id},
        )

    @application.exception_handler(DatabaseOperationError)
    async def handle_database_error(
        request: Request,
        exc: DatabaseOperationError,
    ) -> JSONResponse:
        request_id = _extract_request_id(request)
        body = APIResponse[None](
            request_id=request_id,
            service="platform-db",
            api_version=settings.api_version,
            status="error",
            data=None,
            errors=[ErrorDetail(code=exc.code, message=exc.message)],
            metadata={"retryable": exc.retryable},
        )
        return JSONResponse(
            status_code=exc.http_status,
            content=body.model_dump(mode="json"),
            headers={REQUEST_ID_HEADER: request_id},
        )

    @application.exception_handler(LifecycleError)
    async def handle_lifecycle_error(
        request: Request,
        exc: LifecycleError,
    ) -> JSONResponse:
        request_id = _extract_request_id(request)
        metadata: dict[str, object] = {"retryable": exc.retryable}
        run_id = getattr(exc, "run_id", None)
        if run_id:
            metadata["run_id"] = run_id
        body = APIResponse[None](
            request_id=request_id,
            service=exc.service_name,
            api_version=settings.api_version,
            status="error",
            data=None,
            errors=[ErrorDetail(code=exc.code, message=exc.message)],
            metadata=metadata,
        )
        return JSONResponse(
            status_code=exc.http_status,
            content=body.model_dump(mode="json"),
            headers={REQUEST_ID_HEADER: request_id},
        )

    @application.exception_handler(DocumentUploadError)
    async def handle_document_upload_error(
        request: Request,
        exc: DocumentUploadError,
    ) -> JSONResponse:
        request_id = _extract_request_id(request)
        body = APIResponse[None](
            request_id=request_id,
            service="document-intelligence",
            api_version=settings.api_version,
            status="error",
            data=None,
            errors=[ErrorDetail(code=exc.code, message=exc.message, field=exc.field)],
            metadata={"retryable": False},
        )
        return JSONResponse(
            status_code=exc.http_status,
            content=body.model_dump(mode="json"),
            headers={REQUEST_ID_HEADER: request_id},
        )

    @application.exception_handler(RequestValidationError)
    async def handle_validation_error(
        request: Request,
        exc: RequestValidationError,
    ) -> JSONResponse:
        request_id = _extract_request_id(request)
        errors = [
            ErrorDetail(
                code="VALIDATION_ERROR",
                message=err.get("msg", "Invalid request field"),
                field=".".join(str(part) for part in err.get("loc", ())),
            )
            for err in exc.errors()
        ]
        body = APIResponse[None](
            request_id=request_id,
            service="platform-gateway",
            api_version=settings.api_version,
            status="error",
            data=None,
            errors=errors,
            metadata={"retryable": False},
        )
        return JSONResponse(
            status_code=422,
            content=body.model_dump(mode="json"),
            headers={REQUEST_ID_HEADER: request_id},
        )

    @application.exception_handler(StarletteHTTPException)
    async def handle_http_exception(
        request: Request,
        exc: StarletteHTTPException,
    ) -> JSONResponse:
        request_id = _extract_request_id(request)
        body = APIResponse[None](
            request_id=request_id,
            service="platform-gateway",
            api_version=settings.api_version,
            status="error",
            data=None,
            errors=[ErrorDetail(code=f"HTTP_{exc.status_code}", message=str(exc.detail))],
            metadata={"retryable": exc.status_code >= 500},
        )
        return JSONResponse(
            status_code=exc.status_code,
            content=body.model_dump(mode="json"),
            headers={REQUEST_ID_HEADER: request_id},
        )

    @application.exception_handler(Exception)
    async def handle_unexpected_error(
        request: Request,
        exc: Exception,
    ) -> JSONResponse:
        request_id = _extract_request_id(request)
        body = APIResponse[None](
            request_id=request_id,
            service="platform-gateway",
            api_version=settings.api_version,
            status="error",
            data=None,
            errors=[
                ErrorDetail(
                    code="INTERNAL_SERVER_ERROR",
                    message="An unexpected platform error occurred.",
                )
            ],
            metadata={"retryable": False},
        )
        return JSONResponse(
            status_code=500,
            content=body.model_dump(mode="json"),
            headers={REQUEST_ID_HEADER: request_id},
        )

    return application


app = create_app()
