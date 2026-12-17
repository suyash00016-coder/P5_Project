"""Request/Correlation ID propagation utilities and FastAPI middleware."""

import logging
import re
import time
from contextvars import ContextVar
from uuid import uuid4

from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import Response

REQUEST_ID_HEADER = "X-Request-ID"
_SAFE_REQUEST_ID_PATTERN = re.compile(r"^[A-Za-z0-9_.:-]{1,128}$")
_request_id_ctx: ContextVar[str] = ContextVar("request_id", default="")


def get_request_id() -> str:
    """Return the active request/correlation ID for the current async context."""
    return _request_id_ctx.get()


def set_request_id(request_id: str) -> None:
    """Set the active request/correlation ID in the current async context."""
    _request_id_ctx.set(request_id)


def resolve_request_id(header_value: str | None) -> str:
    """Accept a valid incoming X-Request-ID or generate a fresh req_ identifier."""
    if header_value:
        candidate = header_value.strip()
        if _SAFE_REQUEST_ID_PATTERN.match(candidate):
            return candidate
    return f"req_{uuid4().hex[:16]}"


class RequestIDMiddleware(BaseHTTPMiddleware):
    """Attach/propagate X-Request-ID and emit safe request lifecycle logs."""

    async def dispatch(
        self,
        request: Request,
        call_next: RequestResponseEndpoint,
    ) -> Response:
        from app.observability.logging import log_event

        request_id = resolve_request_id(request.headers.get(REQUEST_ID_HEADER))
        token = _request_id_ctx.set(request_id)
        request.state.request_id = request_id
        start = time.perf_counter()

        try:
            response = await call_next(request)
        except Exception:
            duration_ms = (time.perf_counter() - start) * 1000.0
            log_event(
                logging.ERROR,
                "Unhandled exception during request processing",
                operation=f"{request.method} {request.url.path}",
                status="error",
                duration_ms=duration_ms,
                error_code="INTERNAL_SERVER_ERROR",
                request_id=request_id,
            )
            raise
        else:
            duration_ms = (time.perf_counter() - start) * 1000.0
            response.headers[REQUEST_ID_HEADER] = request_id
            log_event(
                logging.INFO,
                "Request completed",
                operation=f"{request.method} {request.url.path}",
                status="success" if response.status_code < 400 else "error",
                duration_ms=duration_ms,
                request_id=request_id,
                extra_metadata={"http_status": response.status_code},
            )
            return response
        finally:
            _request_id_ctx.reset(token)
