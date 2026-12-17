"""PostgreSQL integration tests for Phase 5 bounded cross-service workflow orchestration."""

import secrets

import httpx
import pytest
from sqlalchemy import select

from app.db.models import AuditEvent, WorkflowRun, WorkflowStep
from app.db.session import DatabaseManager
from app.services.registry import set_service_enabled
from mock_services.agentic_workflow_mock import app as mock_wf_app
from mock_services.document_ai_mock import app as mock_doc_app
from mock_services.risk_ai_mock import app as mock_risk_app
from mock_services.voice_ai_mock import app as mock_voice_app


def _launch_body(
    *,
    case_reference: str | None = None,
    idempotency_key: str | None = None,
    document_type: str = "synthetic_statement",
    content: str = "applicant: Synthetic Flow User\nperiod: 2026-06",
    require_human_review: bool = False,
    include_voice: bool = False,
) -> dict[str, object]:
    ref = case_reference or f"syn_wf_{secrets.token_hex(4)}"
    body: dict[str, object] = {
        "workflow_type": "synthetic_onboarding_case",
        "case_reference": ref,
        "document": {
            "document_id": f"doc_{ref}",
            "document_type": document_type,
            "filename": "synthetic_doc.txt",
            "content_type": "text/plain",
            "content": content,
            "metadata": {"source": "phase5_test"},
        },
        "risk_features": {
            "monthly_synthetic_obligations": 1000.0,
            "synthetic_credit_utilization": 0.2,
            "synthetic_history_months": 36,
            "requested_synthetic_amount": 12000.0,
            "currency": "SYN",
        },
        "summary_notes": "Synthetic onboarding workflow integration test",
        "require_human_review": require_human_review,
        "metadata": {"suite": "phase5"},
    }
    if idempotency_key is not None:
        body["idempotency_key"] = idempotency_key
    if include_voice:
        body["voice_query"] = {
            "session_id": f"sess_{ref}",
            "query_text": "Check status of synthetic case",
            "language": "hi",
            "channel": "text",
        }
    return body


@pytest.mark.anyio
async def test_workflow_sequential_execution_order_request_id_and_persistence(
    make_gateway_app,
    operator_headers,
    viewer_headers,
) -> None:
    """Primary workflow executes P1 -> P2 -> P4 -> optional P3 in order, propagates X-Request-ID, and persists safely."""
    call_log: list[tuple[str, str | None]] = []
    secret_marker = "RAW_DOC_CONTENT_MUST_NOT_PERSIST_P5"

    def _recording_transport(service_key: str, inner_app):
        asgi = httpx.ASGITransport(app=inner_app)

        class _T(httpx.AsyncBaseTransport):
            async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
                call_log.append((service_key, request.headers.get("X-Request-ID")))
                return await asgi.handle_async_request(request)

        return _T()

    app, doc_client = make_gateway_app(
        transport=_recording_transport("document-intelligence", mock_doc_app),
        risk_transport=_recording_transport("risk-ai", mock_risk_app),
        workflow_transport=_recording_transport("agentic-workflow", mock_wf_app),
        voice_transport=_recording_transport("voice-ai", mock_voice_app),
    )

    body = _launch_body(
        content=f"applicant: Synthetic Order Test\nnote: {secret_marker}",
        require_human_review=False,
        include_voice=True,
    )

    async with doc_client, httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        launch_resp = await client.post(
            "/api/v1/orchestrator/workflows",
            json=body,
            headers={**operator_headers, "X-Request-ID": "req_p5_seq_01"},
        )
        assert launch_resp.status_code == 201
        assert launch_resp.headers["X-Request-ID"] == "req_p5_seq_01"

        data = launch_resp.json()["data"]
        run_id = data["run_id"]
        assert data["current_state"] == "COMPLETED"
        assert data["overall_status"] == "COMPLETED"
        assert len(data["steps"]) == 4
        assert [s["service_name"] for s in data["steps"]] == [
            "document-intelligence",
            "risk-ai",
            "agentic-workflow",
            "voice-ai",
        ]
        assert all(s["status"] == "SUCCEEDED" for s in data["steps"])
        assert data["consolidated_output"]["risk_summary"]["risk_category"] == "low"
        assert data["consolidated_output"]["voice_summary"]["language"] == "hi"
        assert secret_marker not in launch_resp.text

        # Invocation order & X-Request-ID propagation across all 4 downstream services
        assert call_log == [
            ("document-intelligence", "req_p5_seq_01"),
            ("risk-ai", "req_p5_seq_01"),
            ("agentic-workflow", "req_p5_seq_01"),
            ("voice-ai", "req_p5_seq_01"),
        ]

        # Viewer can inspect persisted workflows and compatible /runs endpoint
        list_resp = await client.get("/api/v1/orchestrator/workflows", headers=viewer_headers)
        detail_resp = await client.get(
            f"/api/v1/orchestrator/workflows/{run_id}",
            headers=viewer_headers,
        )
        compat_run_resp = await client.get(f"/api/v1/runs/{run_id}", headers=viewer_headers)

    assert list_resp.status_code == 200
    assert any(w["run_id"] == run_id for w in list_resp.json()["data"]["workflows"])
    assert detail_resp.status_code == 200
    assert detail_resp.json()["data"]["current_state"] == "COMPLETED"
    assert compat_run_resp.status_code == 200
    assert len(compat_run_resp.json()["data"]["steps"]) == 4

    # Verify PostgreSQL contains no raw document content and created audit events
    manager: DatabaseManager = app.state.db_manager
    with manager.session_scope() as session:
        run_row = session.scalar(select(WorkflowRun).where(WorkflowRun.run_id == run_id))
        assert run_row is not None
        assert secret_marker not in (run_row.result_summary or "")
        for st in run_row.steps:
            assert secret_marker not in (st.output_summary or "")
        audits = list(session.scalars(select(AuditEvent).where(AuditEvent.run_id == run_id)).all())
        actions = {a.action for a in audits}
        assert {"WORKFLOW_CREATE", "WORKFLOW_STEP", "WORKFLOW_COMPLETE"}.issubset(actions)


@pytest.mark.anyio
async def test_workflow_waiting_state_and_safe_cancellation(
    make_gateway_app,
    operator_headers,
) -> None:
    """Workflow pauses in WAITING when REVIEW_PENDING, allows safe cancel, and rejects cancelling terminal runs."""
    app, doc_client = make_gateway_app()
    waiting_body = _launch_body(require_human_review=True)
    completed_body = _launch_body(require_human_review=False)

    async with doc_client, httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        wait_resp = await client.post(
            "/api/v1/orchestrator/workflows",
            json=waiting_body,
            headers=operator_headers,
        )
        assert wait_resp.status_code == 201
        wait_run_id = wait_resp.json()["data"]["run_id"]
        assert wait_resp.json()["data"]["current_state"] == "WAITING"

        cancel_ok = await client.post(
            f"/api/v1/orchestrator/workflows/{wait_run_id}/cancel",
            headers=operator_headers,
        )
        assert cancel_ok.status_code == 200
        assert cancel_ok.json()["data"]["current_state"] == "CANCELLED"

        # Cancelling again is rejected cleanly
        cancel_again = await client.post(
            f"/api/v1/orchestrator/workflows/{wait_run_id}/cancel",
            headers=operator_headers,
        )
        assert cancel_again.status_code == 409
        assert cancel_again.json()["errors"][0]["code"] == "INVALID_STATE_TRANSITION"

        # Completed workflow cannot be cancelled
        done_resp = await client.post(
            "/api/v1/orchestrator/workflows",
            json=completed_body,
            headers=operator_headers,
        )
        done_run_id = done_resp.json()["data"]["run_id"]
        cancel_done = await client.post(
            f"/api/v1/orchestrator/workflows/{done_run_id}/cancel",
            headers=operator_headers,
        )
        assert cancel_done.status_code == 409
        assert cancel_done.json()["errors"][0]["code"] == "INVALID_STATE_TRANSITION"


@pytest.mark.anyio
async def test_workflow_bounded_retries_and_timeout_failure_preserves_history(
    make_gateway_app,
    operator_headers,
) -> None:
    """Transient Risk AI failure retries once (retry_count=1); persistent timeout fails cleanly and keeps Step 1."""
    # Case 1: 1 transient timeout then success -> succeeds with retry_count=1
    risk_attempts = {"count": 0}
    risk_asgi = httpx.ASGITransport(app=mock_risk_app)

    class _FlakyRiskTransport(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
            risk_attempts["count"] += 1
            if risk_attempts["count"] == 1:
                raise httpx.ReadTimeout("transient timeout", request=request)
            return await risk_asgi.handle_async_request(request)

    app1, doc_client1 = make_gateway_app(risk_transport=_FlakyRiskTransport())
    async with doc_client1, httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app1),
        base_url="http://testserver",
    ) as client:
        ok_resp = await client.post(
            "/api/v1/orchestrator/workflows",
            json=_launch_body(require_human_review=False),
            headers=operator_headers,
        )
    assert ok_resp.status_code == 201
    steps1 = ok_resp.json()["data"]["steps"]
    assert risk_attempts["count"] == 2
    assert steps1[1]["service_name"] == "risk-ai"
    assert steps1[1]["retry_count"] == 1
    assert steps1[1]["status"] == "SUCCEEDED"

    # Case 2: Persistent timeout stops after bounded retry limit and preserves Step 1 SUCCEEDED
    persistent_attempts = {"count": 0}

    def _always_timeout(request: httpx.Request) -> httpx.Response:
        persistent_attempts["count"] += 1
        raise httpx.ReadTimeout("persistent timeout", request=request)

    app2, doc_client2 = make_gateway_app(risk_transport=httpx.MockTransport(_always_timeout))
    async with doc_client2, httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app2),
        base_url="http://testserver",
    ) as client:
        fail_resp = await client.post(
            "/api/v1/orchestrator/workflows",
            json=_launch_body(require_human_review=False),
            headers=operator_headers,
        )
        assert fail_resp.status_code == 504
        fail_body = fail_resp.json()
        assert fail_body["errors"][0]["code"] == "SERVICE_TIMEOUT"
        failed_run_id = fail_body["metadata"]["run_id"]

        detail = await client.get(
            f"/api/v1/orchestrator/workflows/{failed_run_id}",
            headers=operator_headers,
        )

    assert persistent_attempts["count"] == 2  # 1 initial + 1 bounded retry
    detail_data = detail.json()["data"]
    assert detail_data["current_state"] == "FAILED"
    assert detail_data["error_code"] == "SERVICE_TIMEOUT"
    assert len(detail_data["steps"]) == 2
    assert detail_data["steps"][0]["status"] == "SUCCEEDED"
    assert detail_data["steps"][1]["status"] == "FAILED"
    assert detail_data["steps"][1]["retry_count"] == 1
    assert detail_data["steps"][1]["error_code"] == "SERVICE_TIMEOUT"


@pytest.mark.anyio
async def test_workflow_invalid_downstream_response_does_not_retry(
    make_gateway_app,
    operator_headers,
) -> None:
    """Invalid downstream contract response fails immediately (retry_count=0) without retrying."""
    calls = {"count": 0}

    def _bad_json(request: httpx.Request) -> httpx.Response:
        calls["count"] += 1
        return httpx.Response(200, json={"broken": True})

    app, doc_client = make_gateway_app(risk_transport=httpx.MockTransport(_bad_json))
    async with doc_client, httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        resp = await client.post(
            "/api/v1/orchestrator/workflows",
            json=_launch_body(),
            headers=operator_headers,
        )

    assert resp.status_code == 502
    assert resp.json()["errors"][0]["code"] == "INVALID_DOWNSTREAM_RESPONSE"
    assert calls["count"] == 1


@pytest.mark.anyio
async def test_workflow_blocks_dependent_step_on_invalid_mapped_input(
    make_gateway_app,
    operator_headers,
) -> None:
    """If Document AI output lacks income (synthetic_id), Risk AI and Agentic Workflow are not called."""
    risk_called = {"count": 0}
    risk_asgi = httpx.ASGITransport(app=mock_risk_app)

    class _GuardTransport(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
            risk_called["count"] += 1
            return await risk_asgi.handle_async_request(request)

    app, doc_client = make_gateway_app(risk_transport=_GuardTransport())
    async with doc_client, httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        resp = await client.post(
            "/api/v1/orchestrator/workflows",
            json=_launch_body(document_type="synthetic_id"),
            headers=operator_headers,
        )

    assert resp.status_code == 422
    assert resp.json()["errors"][0]["code"] == "STEP_INPUT_VALIDATION_FAILED"
    assert risk_called["count"] == 0


@pytest.mark.anyio
async def test_workflow_disabled_service_blocks_step_and_persists_failure(
    make_gateway_app,
    operator_headers,
) -> None:
    """Disabling risk-ai blocks Step 2 cleanly and preserves Step 1 completion."""
    app, doc_client = make_gateway_app()
    manager: DatabaseManager = app.state.db_manager

    with manager.session_scope() as session:
        set_service_enabled(session, "risk-ai", enabled=False, request_id="req_p5_disable")

    try:
        async with doc_client, httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        ) as client:
            resp = await client.post(
                "/api/v1/orchestrator/workflows",
                json=_launch_body(),
                headers=operator_headers,
            )
            assert resp.status_code == 503
            assert resp.json()["errors"][0]["code"] == "SERVICE_DISABLED"
            run_id = resp.json()["metadata"]["run_id"]
            detail = await client.get(
                f"/api/v1/orchestrator/workflows/{run_id}",
                headers=operator_headers,
            )
        steps = detail.json()["data"]["steps"]
        assert steps[0]["status"] == "SUCCEEDED"
        assert steps[1]["status"] == "FAILED"
        assert steps[1]["error_code"] == "SERVICE_DISABLED"
    finally:
        with manager.session_scope() as session:
            set_service_enabled(session, "risk-ai", enabled=True, request_id="req_p5_enable")


@pytest.mark.anyio
async def test_workflow_duplicate_idempotency_key_and_rbac_enforcement(
    make_gateway_app,
    operator_headers,
    viewer_headers,
) -> None:
    """Duplicate idempotency_key returns 409; unauthenticated returns 401; Viewer gets 403 on launch/cancel."""
    app, doc_client = make_gateway_app()
    idem_key = f"idem_dup_{secrets.token_hex(6)}"
    payload = _launch_body(idempotency_key=idem_key, require_human_review=False)

    async with doc_client, httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        # Unauthenticated rejected
        assert (await client.post("/api/v1/orchestrator/workflows", json=payload)).status_code == 401
        assert (await client.get("/api/v1/orchestrator/workflows")).status_code == 401

        # Viewer cannot launch or cancel
        assert (
            await client.post("/api/v1/orchestrator/workflows", json=payload, headers=viewer_headers)
        ).status_code == 403

        # First execution succeeds
        first = await client.post(
            "/api/v1/orchestrator/workflows",
            json=payload,
            headers=operator_headers,
        )
        assert first.status_code == 201
        first_run_id = first.json()["data"]["run_id"]

        # Duplicate execution blocked with 409 + existing_run_id
        dup = await client.post(
            "/api/v1/orchestrator/workflows",
            json=payload,
            headers=operator_headers,
        )
        assert dup.status_code == 409
        assert dup.json()["errors"][0]["code"] == "DUPLICATE_IDEMPOTENCY_KEY"
        assert dup.json()["metadata"]["existing_run_id"] == first_run_id

        # Viewer cannot cancel
        assert (
            await client.post(
                f"/api/v1/orchestrator/workflows/{first_run_id}/cancel",
                headers=viewer_headers,
            )
        ).status_code == 403
        # Missing workflow returns 404
        assert (
            await client.get("/api/v1/orchestrator/workflows/run_missing", headers=viewer_headers)
        ).status_code == 404
