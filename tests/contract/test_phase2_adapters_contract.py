"""Contract tests for Risk AI, Voice AI, and Agentic Workflow HTTPX adapters."""

import httpx
import pytest

from app.adapters.agentic_workflow import AgenticWorkflowAdapter
from app.adapters.base import PlatformAdapterError
from app.adapters.risk_ai import RiskAIAdapter
from app.adapters.voice_ai import VoiceAIAdapter
from app.core.config import Settings
from app.schemas.risk import RiskEvaluateRequest
from app.schemas.voice import VoiceAssistRequest
from app.schemas.workflow import WorkflowCaseRequest
from mock_services.agentic_workflow_mock import app as mock_workflow_app
from mock_services.risk_ai_mock import app as mock_risk_app
from mock_services.voice_ai_mock import app as mock_voice_app


class _HeaderInspectingTransport(httpx.AsyncBaseTransport):
    """Captures outbound request headers while delegating to an inner transport."""

    def __init__(self, inner: httpx.AsyncBaseTransport) -> None:
        self._inner = inner
        self.request_ids: list[str | None] = []

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        self.request_ids.append(request.headers.get("X-Request-ID"))
        return await self._inner.handle_async_request(request)


@pytest.mark.anyio
async def test_risk_adapter_contract_with_mock_service(
    test_settings: Settings,
    synthetic_risk_payload: dict[str, object],
) -> None:
    """RiskAIAdapter communicates with mock service, propagates request ID, and validates response."""
    transport = _HeaderInspectingTransport(httpx.ASGITransport(app=mock_risk_app))
    req = RiskEvaluateRequest.model_validate(synthetic_risk_payload)

    async with httpx.AsyncClient(
        transport=transport,
        base_url=test_settings.risk_ai_base_url,
    ) as client:
        adapter = RiskAIAdapter(settings=test_settings, http_client=client)
        data, duration_ms = await adapter.evaluate(req, request_id="req_risk_contract_01")

    assert transport.request_ids == ["req_risk_contract_01"]
    assert duration_ms >= 0.0
    assert data.case_id == "syn_case_001"
    assert 0.0 <= data.educational_risk_score <= 100.0
    assert data.risk_category in {"low", "moderate", "elevated", "high"}
    assert "educational" in data.educational_disclaimer.lower()
    assert data.service_mode == "mock"
    assert data.synthetic_data is True


@pytest.mark.anyio
async def test_voice_adapter_contract_with_mock_service(
    test_settings: Settings,
    synthetic_voice_payload: dict[str, object],
) -> None:
    """VoiceAIAdapter communicates with mock service, propagates request ID, and keeps language."""
    transport = _HeaderInspectingTransport(httpx.ASGITransport(app=mock_voice_app))
    req = VoiceAssistRequest.model_validate(synthetic_voice_payload)

    async with httpx.AsyncClient(
        transport=transport,
        base_url=test_settings.voice_ai_base_url,
    ) as client:
        adapter = VoiceAIAdapter(settings=test_settings, http_client=client)
        data, duration_ms = await adapter.assist(req, request_id="req_voice_contract_01")

    assert transport.request_ids == ["req_voice_contract_01"]
    assert duration_ms >= 0.0
    assert data.session_id == "syn_sess_001"
    assert data.language == "hi"
    assert data.service_mode == "mock"
    assert data.synthetic_data is True


@pytest.mark.anyio
async def test_workflow_adapter_contract_with_mock_service(
    test_settings: Settings,
    synthetic_workflow_payload: dict[str, object],
) -> None:
    """AgenticWorkflowAdapter creates bounded case and returns REVIEW_PENDING checkpoint."""
    transport = _HeaderInspectingTransport(httpx.ASGITransport(app=mock_workflow_app))
    req = WorkflowCaseRequest.model_validate(synthetic_workflow_payload)

    async with httpx.AsyncClient(
        transport=transport,
        base_url=test_settings.agentic_workflow_base_url,
    ) as client:
        adapter = AgenticWorkflowAdapter(settings=test_settings, http_client=client)
        data, duration_ms = await adapter.create_case(req, request_id="req_wf_contract_01")

    assert transport.request_ids == ["req_wf_contract_01"]
    assert duration_ms >= 0.0
    assert data.case_reference == "syn_case_001"
    assert data.execution_status == "REVIEW_PENDING"
    assert data.human_review_required is True
    assert data.service_mode == "mock"
    assert data.synthetic_data is True


@pytest.mark.anyio
@pytest.mark.parametrize("service_kind", ["risk", "voice", "workflow"])
async def test_phase2_adapters_reject_missing_and_unknown_downstream_fields(
    test_settings: Settings,
    synthetic_risk_payload: dict[str, object],
    synthetic_voice_payload: dict[str, object],
    synthetic_workflow_payload: dict[str, object],
    service_kind: str,
) -> None:
    """Adapters reject downstream payloads with missing required fields or unknown fields."""

    def _invalid_envelope_missing(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "request_id": "req_1",
                "service": "mock",
                "api_version": "v1",
                "status": "success",
                "data": {"incomplete": True},
                "errors": [],
                "metadata": {},
            },
        )

    def _invalid_envelope_unknown(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "request_id": "req_1",
                "service": "mock",
                "api_version": "v1",
                "status": "success",
                "data": None,
                "errors": [],
                "metadata": {},
                "unexpected_top_field": "bad",
            },
        )

    for handler in (_invalid_envelope_missing, _invalid_envelope_unknown):
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(handler),
            base_url="http://mock.local",
        ) as client:
            with pytest.raises(PlatformAdapterError) as exc_info:
                if service_kind == "risk":
                    await RiskAIAdapter(settings=test_settings, http_client=client).evaluate(
                        RiskEvaluateRequest.model_validate(synthetic_risk_payload),
                        "req_bad_01",
                    )
                elif service_kind == "voice":
                    await VoiceAIAdapter(settings=test_settings, http_client=client).assist(
                        VoiceAssistRequest.model_validate(synthetic_voice_payload),
                        "req_bad_01",
                    )
                else:
                    await AgenticWorkflowAdapter(settings=test_settings, http_client=client).create_case(
                        WorkflowCaseRequest.model_validate(synthetic_workflow_payload),
                        "req_bad_01",
                    )
        assert exc_info.value.code == "INVALID_DOWNSTREAM_RESPONSE"
        assert exc_info.value.http_status == 502
        assert exc_info.value.retryable is False


@pytest.mark.anyio
@pytest.mark.parametrize("service_kind", ["risk", "voice", "workflow"])
async def test_phase2_adapters_normalize_timeout_unavailable_and_4xx(
    test_settings: Settings,
    synthetic_risk_payload: dict[str, object],
    synthetic_voice_payload: dict[str, object],
    synthetic_workflow_payload: dict[str, object],
    service_kind: str,
) -> None:
    """All Phase 2 adapters normalize timeouts, connection errors, 5xx, and 4xx uniformly."""

    async def _invoke(client: httpx.AsyncClient) -> None:
        if service_kind == "risk":
            await RiskAIAdapter(settings=test_settings, http_client=client).evaluate(
                RiskEvaluateRequest.model_validate(synthetic_risk_payload),
                "req_err_01",
            )
        elif service_kind == "voice":
            await VoiceAIAdapter(settings=test_settings, http_client=client).assist(
                VoiceAssistRequest.model_validate(synthetic_voice_payload),
                "req_err_01",
            )
        else:
            await AgenticWorkflowAdapter(settings=test_settings, http_client=client).create_case(
                WorkflowCaseRequest.model_validate(synthetic_workflow_payload),
                "req_err_01",
            )

    def _timeout(req: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timeout", request=req)

    def _connect_err(req: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down", request=req)

    def _rejected(req: httpx.Request) -> httpx.Response:
        return httpx.Response(422, json={"detail": "bad payload"})

    cases = [
        (_timeout, "SERVICE_TIMEOUT", 504, True),
        (_connect_err, "SERVICE_UNAVAILABLE", 503, True),
        (_rejected, "DOWNSTREAM_REJECTED", 422, False),
    ]
    for handler, expected_code, expected_status, expected_retryable in cases:
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(handler),
            base_url="http://mock.local",
        ) as client:
            with pytest.raises(PlatformAdapterError) as exc_info:
                await _invoke(client)
        assert exc_info.value.code == expected_code
        assert exc_info.value.http_status == expected_status
        assert exc_info.value.retryable is expected_retryable


@pytest.mark.anyio
async def test_phase2_adapters_real_mode_rejects_mock_responses(
    synthetic_risk_payload: dict[str, object],
    synthetic_voice_payload: dict[str, object],
    synthetic_workflow_payload: dict[str, object],
) -> None:
    """Adapters configured in real mode must reject mock-labeled downstream responses."""
    real_settings = Settings(
        app_env="test",
        risk_ai_mode="real",
        voice_ai_mode="real",
        agentic_workflow_mode="real",
    )

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=mock_risk_app),
        base_url=real_settings.risk_ai_base_url,
    ) as client:
        with pytest.raises(PlatformAdapterError) as risk_exc:
            await RiskAIAdapter(settings=real_settings, http_client=client).evaluate(
                RiskEvaluateRequest.model_validate(synthetic_risk_payload),
                "req_real_01",
            )
    assert risk_exc.value.code == "MODE_MISMATCH"

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=mock_voice_app),
        base_url=real_settings.voice_ai_base_url,
    ) as client:
        with pytest.raises(PlatformAdapterError) as voice_exc:
            await VoiceAIAdapter(settings=real_settings, http_client=client).assist(
                VoiceAssistRequest.model_validate(synthetic_voice_payload),
                "req_real_02",
            )
    assert voice_exc.value.code == "MODE_MISMATCH"

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=mock_workflow_app),
        base_url=real_settings.agentic_workflow_base_url,
    ) as client:
        with pytest.raises(PlatformAdapterError) as wf_exc:
            await AgenticWorkflowAdapter(settings=real_settings, http_client=client).create_case(
                WorkflowCaseRequest.model_validate(synthetic_workflow_payload),
                "req_real_03",
            )
    assert wf_exc.value.code == "MODE_MISMATCH"
