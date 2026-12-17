"""Integration tests for /api/v1/health and /api/v1/documents/extract endpoints."""

import httpx
import pytest


@pytest.mark.anyio
async def test_health_endpoint_healthy_with_mock_service(make_gateway_app) -> None:
    """GET /api/v1/health reports healthy when mock Document AI service responds."""
    app, downstream_client = make_gateway_app()
    async with downstream_client, httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        response = await client.get(
            "/api/v1/health",
            headers={"X-Request-ID": "req_health_ok"},
        )

    assert response.status_code == 200
    assert response.headers["X-Request-ID"] == "req_health_ok"
    body = response.json()
    assert body["request_id"] == "req_health_ok"
    assert body["service"] == "platform-gateway"
    assert body["api_version"] == "v1"
    assert body["status"] == "success"
    assert body["errors"] == []
    assert body["data"]["platform_status"] == "healthy"
    dep = body["data"]["dependencies"]["document-intelligence"]
    assert dep["status"] == "healthy"
    assert dep["mode"] == "mock"


@pytest.mark.anyio
async def test_health_endpoint_degraded_when_downstream_unavailable(make_gateway_app) -> None:
    """GET /api/v1/health returns controlled degraded status if Document AI is unreachable."""

    def _down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("Service down", request=request)

    app, downstream_client = make_gateway_app(transport=httpx.MockTransport(_down))
    async with downstream_client, httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        response = await client.get("/api/v1/health")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "success"
    assert body["data"]["platform_status"] == "degraded"
    dep = body["data"]["dependencies"]["document-intelligence"]
    assert dep["status"] == "unavailable"
    assert dep["error_code"] == "SERVICE_UNAVAILABLE"


@pytest.mark.anyio
async def test_extract_endpoint_success_end_to_end(
    make_gateway_app,
    synthetic_extract_payload,
    operator_headers,
) -> None:
    """POST /api/v1/documents/extract succeeds end-to-end with mock Document AI."""
    app, downstream_client = make_gateway_app()
    async with downstream_client, httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        response = await client.post(
            "/api/v1/documents/extract",
            json=synthetic_extract_payload,
            headers={**operator_headers, "X-Request-ID": "req_e2e_extract_01"},
        )

    assert response.status_code == 200
    assert response.headers["X-Request-ID"] == "req_e2e_extract_01"
    body = response.json()
    assert body["request_id"] == "req_e2e_extract_01"
    assert body["service"] == "document-intelligence"
    assert body["api_version"] == "v1"
    assert body["status"] == "success"
    assert body["errors"] == []
    assert body["metadata"]["mode"] == "mock"
    assert body["metadata"]["synthetic"] is True
    assert body["data"]["document_id"] == "syn_doc_001"
    assert body["data"]["service_mode"] == "mock"
    assert body["data"]["extracted_fields"]["applicant_alias"] == "Synthetic Applicant Alpha"


@pytest.mark.anyio
async def test_extract_endpoint_validation_error_uses_common_envelope(
    make_gateway_app,
    operator_headers,
) -> None:
    """Invalid gateway payload returns 422 in the standard error envelope with X-Request-ID."""
    app, downstream_client = make_gateway_app()
    async with downstream_client, httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        response = await client.post(
            "/api/v1/documents/extract",
            json={"document_id": "bad", "document_type": "invalid_type"},
            headers={**operator_headers, "X-Request-ID": "req_val_err_01"},
        )

    assert response.status_code == 422
    assert response.headers["X-Request-ID"] == "req_val_err_01"
    body = response.json()
    assert body["request_id"] == "req_val_err_01"
    assert body["status"] == "error"
    assert body["data"] is None
    assert len(body["errors"]) >= 1
    assert body["errors"][0]["code"] == "VALIDATION_ERROR"


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("transport_handler", "expected_status", "expected_code", "expected_retryable"),
    [
        (
            lambda req: (_ for _ in ()).throw(httpx.ReadTimeout("timeout", request=req)),
            504,
            "SERVICE_TIMEOUT",
            True,
        ),
        (
            lambda req: (_ for _ in ()).throw(httpx.ConnectError("down", request=req)),
            503,
            "SERVICE_UNAVAILABLE",
            True,
        ),
        (
            lambda req: httpx.Response(200, json={"broken": True}),
            502,
            "INVALID_DOWNSTREAM_RESPONSE",
            False,
        ),
    ],
)
async def test_extract_endpoint_failure_modes_return_controlled_envelopes(
    make_gateway_app,
    synthetic_extract_payload,
    operator_headers,
    transport_handler,
    expected_status: int,
    expected_code: str,
    expected_retryable: bool,
) -> None:
    """Timeout, service outage, and invalid downstream responses return controlled errors."""
    app, downstream_client = make_gateway_app(
        transport=httpx.MockTransport(transport_handler),
    )
    async with downstream_client, httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        response = await client.post(
            "/api/v1/documents/extract",
            json=synthetic_extract_payload,
            headers={**operator_headers, "X-Request-ID": "req_fail_01"},
        )

    assert response.status_code == expected_status
    assert response.headers["X-Request-ID"] == "req_fail_01"
    body = response.json()
    assert body["request_id"] == "req_fail_01"
    assert body["status"] == "error"
    assert body["data"] is None
    assert body["errors"][0]["code"] == expected_code
    assert body["metadata"]["retryable"] is expected_retryable
