"""Unit tests for FastAPI startup, OpenAPI docs, Request ID middleware, and safe logging."""

import logging

import httpx
import pytest
from fastapi.testclient import TestClient

from app.main import create_app


def test_app_startup_and_openapi_docs(test_settings) -> None:
    """FastAPI application starts and serves OpenAPI schema and Swagger docs."""
    app = create_app(custom_settings=test_settings)
    with TestClient(app) as client:
        openapi_resp = client.get("/openapi.json")
        docs_resp = client.get("/docs")

    assert openapi_resp.status_code == 200
    schema = openapi_resp.json()
    assert schema["info"]["title"] == test_settings.app_name
    assert "/api/v1/health" in schema["paths"]
    assert "/api/v1/documents/extract" in schema["paths"]
    assert docs_resp.status_code == 200


@pytest.mark.anyio
async def test_request_id_generated_when_missing(make_gateway_app) -> None:
    """Middleware generates a req_ ID when X-Request-ID is absent and returns it."""
    app, downstream_client = make_gateway_app()
    async with downstream_client, httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        response = await client.get("/api/v1/health")

    assert response.status_code == 200
    header_id = response.headers.get("X-Request-ID")
    assert header_id is not None
    assert header_id.startswith("req_")
    assert response.json()["request_id"] == header_id


@pytest.mark.anyio
async def test_request_id_accepts_valid_and_rejects_unsafe_header(make_gateway_app) -> None:
    """Valid X-Request-ID is preserved; malformed header values are replaced safely."""
    app, downstream_client = make_gateway_app()
    async with downstream_client, httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        valid_resp = await client.get(
            "/api/v1/health",
            headers={"X-Request-ID": "trace-abc-123"},
        )
        unsafe_resp = await client.get(
            "/api/v1/health",
            headers={"X-Request-ID": "bad header with spaces!@#"},
        )

    assert valid_resp.headers["X-Request-ID"] == "trace-abc-123"
    assert valid_resp.json()["request_id"] == "trace-abc-123"

    fallback_id = unsafe_resp.headers["X-Request-ID"]
    assert fallback_id.startswith("req_")
    assert unsafe_resp.json()["request_id"] == fallback_id


@pytest.mark.anyio
async def test_logging_never_records_document_contents(
    make_gateway_app,
    synthetic_extract_payload,
    operator_headers,
) -> None:
    """Structured logs must never contain raw document content."""
    secret_marker = "SYNTHETIC_SENSITIVE_MARKER_998877"
    payload = dict(synthetic_extract_payload)
    payload["content"] = f"applicant: Test\nnote: {secret_marker}"

    captured_records: list[logging.LogRecord] = []

    class _CaptureHandler(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            captured_records.append(record)

    finai_logger = logging.getLogger("finai")
    handler = _CaptureHandler()
    finai_logger.addHandler(handler)
    try:
        app, downstream_client = make_gateway_app()
        async with downstream_client, httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        ) as client:
            response = await client.post(
                "/api/v1/documents/extract",
                json=payload,
                headers=operator_headers,
            )
    finally:
        finai_logger.removeHandler(handler)

    assert response.status_code == 200
    assert len(captured_records) >= 2
    for record in captured_records:
        assert secret_marker not in record.getMessage()
        assert secret_marker not in repr(record.__dict__)
