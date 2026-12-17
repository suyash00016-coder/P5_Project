"""Contract tests for the Document Intelligence HTTPX adapter."""

import httpx
import pytest

from app.adapters.document_ai import DocumentAIAdapter, DocumentAIAdapterError
from app.core.config import Settings
from app.schemas.document import DocumentExtractRequest
from mock_services.document_ai_mock import app as mock_document_ai_app


@pytest.mark.anyio
async def test_adapter_extract_contract_with_mock_service(
    test_settings: Settings,
    synthetic_extract_payload: dict[str, object],
) -> None:
    """Adapter communicates with the mock service, propagates request ID, and labels mock mode."""
    seen_headers: list[str | None] = []
    asgi_transport = httpx.ASGITransport(app=mock_document_ai_app)

    class _InspectingTransport(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
            seen_headers.append(request.headers.get("X-Request-ID"))
            return await asgi_transport.handle_async_request(request)

    req_model = DocumentExtractRequest.model_validate(synthetic_extract_payload)
    async with httpx.AsyncClient(
        transport=_InspectingTransport(),
        base_url=test_settings.document_ai_base_url,
    ) as client:
        adapter = DocumentAIAdapter(settings=test_settings, http_client=client)
        data, duration_ms = await adapter.extract(req_model, request_id="req_contract_001")

    assert seen_headers == ["req_contract_001"]
    assert duration_ms >= 0.0
    assert data.document_id == "syn_doc_001"
    assert data.service_mode == "mock"
    assert data.synthetic_data is True
    assert data.extracted_fields["applicant_alias"] == "Synthetic Applicant Alpha"


@pytest.mark.anyio
async def test_adapter_handles_timeout_as_service_timeout(
    test_settings: Settings,
    synthetic_extract_payload: dict[str, object],
) -> None:
    """HTTPX timeout is translated to standardized SERVICE_TIMEOUT (504, retryable)."""

    def _timeout_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("Simulated read timeout", request=request)

    req_model = DocumentExtractRequest.model_validate(synthetic_extract_payload)
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(_timeout_handler),
        base_url=test_settings.document_ai_base_url,
    ) as client:
        adapter = DocumentAIAdapter(settings=test_settings, http_client=client)
        with pytest.raises(DocumentAIAdapterError) as exc_info:
            await adapter.extract(req_model, request_id="req_timeout_01")

    assert exc_info.value.code == "SERVICE_TIMEOUT"
    assert exc_info.value.http_status == 504
    assert exc_info.value.retryable is True


@pytest.mark.anyio
async def test_adapter_handles_connection_error_and_5xx_as_unavailable(
    test_settings: Settings,
    synthetic_extract_payload: dict[str, object],
) -> None:
    """Connection errors and 5xx downstream responses translate to SERVICE_UNAVAILABLE (503)."""
    req_model = DocumentExtractRequest.model_validate(synthetic_extract_payload)

    def _connect_error_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("Connection refused", request=request)

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(_connect_error_handler),
        base_url=test_settings.document_ai_base_url,
    ) as client:
        adapter = DocumentAIAdapter(settings=test_settings, http_client=client)
        with pytest.raises(DocumentAIAdapterError) as conn_exc:
            await adapter.extract(req_model, request_id="req_conn_01")

    assert conn_exc.value.code == "SERVICE_UNAVAILABLE"
    assert conn_exc.value.http_status == 503
    assert conn_exc.value.retryable is True

    def _server_error_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(502, json={"detail": "bad gateway"})

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(_server_error_handler),
        base_url=test_settings.document_ai_base_url,
    ) as client:
        adapter = DocumentAIAdapter(settings=test_settings, http_client=client)
        with pytest.raises(DocumentAIAdapterError) as server_exc:
            await adapter.extract(req_model, request_id="req_5xx_01")

    assert server_exc.value.code == "SERVICE_UNAVAILABLE"
    assert server_exc.value.http_status == 503


@pytest.mark.anyio
@pytest.mark.parametrize(
    "response_factory",
    [
        lambda req: httpx.Response(200, content=b"not-valid-json"),
        lambda req: httpx.Response(200, json={"unexpected": "schema"}),
        lambda req: httpx.Response(
            200,
            json={
                "request_id": "req_bad",
                "service": "doc-ai",
                "status": "success",
                "mode": "mock",
                "synthetic": True,
                "document_id": "syn_doc_001",
                "document_type": "synthetic_statement",
                "extracted_fields": {},
                "confidence_scores": {"field": 2.5},
            },
        ),
    ],
)
async def test_adapter_rejects_invalid_downstream_responses(
    test_settings: Settings,
    synthetic_extract_payload: dict[str, object],
    response_factory,
) -> None:
    """Invalid JSON or contract-violating downstream responses raise INVALID_DOWNSTREAM_RESPONSE."""
    req_model = DocumentExtractRequest.model_validate(synthetic_extract_payload)
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(response_factory),
        base_url=test_settings.document_ai_base_url,
    ) as client:
        adapter = DocumentAIAdapter(settings=test_settings, http_client=client)
        with pytest.raises(DocumentAIAdapterError) as exc_info:
            await adapter.extract(req_model, request_id="req_invalid_01")

    assert exc_info.value.code == "INVALID_DOWNSTREAM_RESPONSE"
    assert exc_info.value.http_status == 502
    assert exc_info.value.retryable is False


@pytest.mark.anyio
async def test_adapter_real_mode_rejects_mock_response(
    synthetic_extract_payload: dict[str, object],
) -> None:
    """When configured for real mode, adapter must not silently accept mock responses."""
    real_settings = Settings(
        app_env="test",
        document_ai_base_url="http://mock-document-ai.local",
        document_ai_mode="real",
    )
    req_model = DocumentExtractRequest.model_validate(synthetic_extract_payload)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=mock_document_ai_app),
        base_url=real_settings.document_ai_base_url,
    ) as client:
        adapter = DocumentAIAdapter(settings=real_settings, http_client=client)
        with pytest.raises(DocumentAIAdapterError) as exc_info:
            await adapter.extract(req_model, request_id="req_mode_01")

    assert exc_info.value.code == "MODE_MISMATCH"
    assert exc_info.value.http_status == 502
