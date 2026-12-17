"""Integration tests for Phase 2 gateway routes and multi-service health checks."""

import httpx
import pytest


@pytest.mark.anyio
async def test_health_endpoint_reports_all_four_services(make_gateway_app) -> None:
    """GET /api/v1/health reports healthy status for all four AI services."""
    app, doc_client = make_gateway_app()
    async with doc_client, httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        response = await client.get(
            "/api/v1/health",
            headers={"X-Request-ID": "req_all_health_01"},
        )

    assert response.status_code == 200
    body = response.json()
    assert body["data"]["platform_status"] == "healthy"
    deps = body["data"]["dependencies"]
    assert set(deps.keys()) == {
        "document-intelligence",
        "risk-ai",
        "voice-ai",
        "agentic-workflow",
    }
    for dep in deps.values():
        assert dep["status"] == "healthy"
        assert dep["mode"] == "mock"


@pytest.mark.anyio
async def test_health_endpoint_degraded_if_any_phase2_service_down(make_gateway_app) -> None:
    """GET /api/v1/health becomes degraded if any single AI dependency is unreachable."""

    def _down(req: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("risk service down", request=req)

    app, doc_client = make_gateway_app(risk_transport=httpx.MockTransport(_down))
    async with doc_client, httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        response = await client.get("/api/v1/health")

    assert response.status_code == 200
    body = response.json()
    assert body["data"]["platform_status"] == "degraded"
    assert body["data"]["dependencies"]["risk-ai"]["status"] == "unavailable"
    assert body["data"]["dependencies"]["risk-ai"]["error_code"] == "SERVICE_UNAVAILABLE"
    assert body["data"]["dependencies"]["document-intelligence"]["status"] == "healthy"


@pytest.mark.anyio
async def test_risk_evaluate_endpoint_end_to_end(
    make_gateway_app,
    synthetic_risk_payload,
    operator_headers,
) -> None:
    """POST /api/v1/risk/evaluate returns educational mock score inside common envelope."""
    app, doc_client = make_gateway_app()
    async with doc_client, httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        response = await client.post(
            "/api/v1/risk/evaluate",
            json=synthetic_risk_payload,
            headers={**operator_headers, "X-Request-ID": "req_e2e_risk_01"},
        )

    assert response.status_code == 200
    assert response.headers["X-Request-ID"] == "req_e2e_risk_01"
    body = response.json()
    assert body["request_id"] == "req_e2e_risk_01"
    assert body["service"] == "risk-ai"
    assert body["api_version"] == "v1"
    assert body["status"] == "success"
    assert body["errors"] == []
    assert body["metadata"]["mode"] == "mock"
    assert body["metadata"]["educational_only"] is True
    assert body["data"]["case_id"] == "syn_case_001"
    assert body["data"]["service_mode"] == "mock"


@pytest.mark.anyio
async def test_voice_assist_endpoint_end_to_end(
    make_gateway_app,
    synthetic_voice_payload,
    operator_headers,
) -> None:
    """POST /api/v1/voice/assist returns multilingual mock response inside common envelope."""
    app, doc_client = make_gateway_app()
    async with doc_client, httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        response = await client.post(
            "/api/v1/voice/assist",
            json=synthetic_voice_payload,
            headers={**operator_headers, "X-Request-ID": "req_e2e_voice_01"},
        )

    assert response.status_code == 200
    assert response.headers["X-Request-ID"] == "req_e2e_voice_01"
    body = response.json()
    assert body["request_id"] == "req_e2e_voice_01"
    assert body["service"] == "voice-ai"
    assert body["status"] == "success"
    assert body["metadata"]["mode"] == "mock"
    assert body["metadata"]["language"] == "hi"
    assert body["data"]["language"] == "hi"
    assert body["data"]["service_mode"] == "mock"


@pytest.mark.anyio
async def test_workflow_cases_endpoint_end_to_end(
    make_gateway_app,
    synthetic_workflow_payload,
    operator_headers,
) -> None:
    """POST /api/v1/workflows/cases returns bounded REVIEW_PENDING state inside common envelope."""
    app, doc_client = make_gateway_app()
    async with doc_client, httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        response = await client.post(
            "/api/v1/workflows/cases",
            json=synthetic_workflow_payload,
            headers={**operator_headers, "X-Request-ID": "req_e2e_wf_01"},
        )

    assert response.status_code == 200
    assert response.headers["X-Request-ID"] == "req_e2e_wf_01"
    body = response.json()
    assert body["request_id"] == "req_e2e_wf_01"
    assert body["service"] == "agentic-workflow"
    assert body["status"] == "success"
    assert body["metadata"]["mode"] == "mock"
    assert body["metadata"]["bounded"] is True
    assert body["data"]["execution_status"] == "REVIEW_PENDING"
    assert body["data"]["human_review_required"] is True
    assert body["data"]["service_mode"] == "mock"


@pytest.mark.anyio
async def test_phase2_endpoints_handle_invalid_payloads_and_downstream_failures(
    make_gateway_app,
    synthetic_risk_payload,
    synthetic_voice_payload,
    synthetic_workflow_payload,
    operator_headers,
) -> None:
    """Gateway validates invalid inputs (422) and normalizes downstream timeouts (504)."""

    def _timeout(req: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timeout", request=req)

    app, doc_client = make_gateway_app(
        risk_transport=httpx.MockTransport(_timeout),
        voice_transport=httpx.MockTransport(_timeout),
        workflow_transport=httpx.MockTransport(_timeout),
    )
    async with doc_client, httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        bad_risk = await client.post(
            "/api/v1/risk/evaluate",
            json={"case_id": "c1", "unknown": "x"},
            headers={**operator_headers, "X-Request-ID": "req_bad_risk"},
        )
        timeout_risk = await client.post(
            "/api/v1/risk/evaluate",
            json=synthetic_risk_payload,
            headers={**operator_headers, "X-Request-ID": "req_to_risk"},
        )
        timeout_voice = await client.post(
            "/api/v1/voice/assist",
            json=synthetic_voice_payload,
            headers={**operator_headers, "X-Request-ID": "req_to_voice"},
        )
        timeout_wf = await client.post(
            "/api/v1/workflows/cases",
            json=synthetic_workflow_payload,
            headers={**operator_headers, "X-Request-ID": "req_to_wf"},
        )

    assert bad_risk.status_code == 422
    assert bad_risk.json()["errors"][0]["code"] == "VALIDATION_ERROR"
    assert bad_risk.headers["X-Request-ID"] == "req_bad_risk"

    for resp, expected_service in (
        (timeout_risk, "risk-ai"),
        (timeout_voice, "voice-ai"),
        (timeout_wf, "agentic-workflow"),
    ):
        assert resp.status_code == 504
        body = resp.json()
        assert body["service"] == expected_service
        assert body["status"] == "error"
        assert body["data"] is None
        assert body["errors"][0]["code"] == "SERVICE_TIMEOUT"
        assert body["metadata"]["retryable"] is True
