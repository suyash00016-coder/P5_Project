"""Shared Starlette helpers for Project 1-4 HTTP wrappers (stdlib + starlette only)."""

from __future__ import annotations

import json
import re
from typing import Any
from uuid import uuid4

from starlette.requests import Request
from starlette.responses import JSONResponse

REQUEST_ID_HEADER = "X-Request-ID"
_SAFE_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,128}$")


def resolve_request_id(request: Request) -> str:
    """Accept safe incoming X-Request-ID or generate a fresh req_ identifier."""
    raw = request.headers.get(REQUEST_ID_HEADER)
    if raw:
        candidate = raw.strip()
        if _SAFE_REQUEST_ID_RE.match(candidate):
            return candidate
    return f"req_{uuid4().hex[:16]}"


def envelope_response(
    *,
    request_id: str,
    service: str,
    status: str,
    data: dict[str, Any] | None,
    errors: list[dict[str, Any]] | None = None,
    metadata: dict[str, Any] | None = None,
    status_code: int = 200,
) -> JSONResponse:
    """Build a Project 5 compatible APIResponse envelope without exposing secrets."""
    payload = {
        "request_id": request_id,
        "service": service,
        "api_version": "v1",
        "status": status,
        "data": data,
        "errors": errors or [],
        "metadata": metadata or {},
    }
    return JSONResponse(
        status_code=status_code,
        content=payload,
        headers={REQUEST_ID_HEADER: request_id},
    )


def error_envelope(
    *,
    request_id: str,
    service: str,
    code: str,
    message: str,
    status_code: int,
    retryable: bool = False,
    extra_metadata: dict[str, Any] | None = None,
) -> JSONResponse:
    """Build a standardized error envelope response."""
    meta: dict[str, Any] = {"mode": "real", "retryable": retryable}
    if extra_metadata:
        meta.update(extra_metadata)
    return envelope_response(
        request_id=request_id,
        service=service,
        status="error",
        data=None,
        errors=[{"code": code, "message": message, "field": None}],
        metadata=meta,
        status_code=status_code,
    )


async def read_json_body(request: Request) -> dict[str, Any]:
    """Parse JSON request body as a dict, raising ValueError on invalid input."""
    raw = await request.body()
    if not raw:
        raise ValueError("Request body must not be empty.")
    parsed = json.loads(raw)
    if not isinstance(parsed, dict):
        raise ValueError("Request JSON body must be an object.")
    return parsed
