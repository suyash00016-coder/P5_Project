"""PostgreSQL persistence, Service Registry, and Phase 3 API integration tests."""

import httpx
import pytest
from sqlalchemy import inspect, select

from app.core.config import Settings
from app.db.models import AuditEvent, ServiceRegistry, WorkflowRun, WorkflowStep
from app.db.session import DatabaseManager, DatabaseOperationError, get_db
from app.services.registry import (
    DuplicateServiceError,
    InvalidServiceConfigError,
    register_service,
    set_service_enabled,
    update_service_config,
)


def test_postgresql_connectivity_and_schema_tables(test_settings: Settings) -> None:
    """Verify PostgreSQL finai_platform_test connectivity and all four Phase 3 tables."""
    manager = DatabaseManager(test_settings)
    try:
        assert manager.check_connectivity() is True
        inspector = inspect(manager.engine)
        tables = set(inspector.get_table_names())
        assert {
            "service_registry",
            "workflow_runs",
            "workflow_steps",
            "audit_events",
        }.issubset(tables)
    finally:
        manager.dispose()


def test_service_registration_duplicate_and_validation(test_settings: Settings) -> None:
    """Verify registration, duplicate prevention, invalid config rejection, and audit log."""
    manager = DatabaseManager(test_settings)
    try:
        with manager.session_scope() as session:
            custom_name = "synthetic-test-svc"
            existing = session.scalar(
                select(ServiceRegistry).where(ServiceRegistry.service_name == custom_name)
            )
            if existing is not None:
                session.delete(existing)
                session.commit()

            created = register_service(
                session,
                service_name=custom_name,
                base_url="http://127.0.0.1:8099",
                api_version="v1",
                enabled=True,
                mode="mock",
                health_endpoint="/health",
                request_id="req_reg_test_01",
            )
            assert created.service_name == custom_name
            assert created.mode == "mock"

            with pytest.raises(DuplicateServiceError):
                register_service(
                    session,
                    service_name=custom_name,
                    base_url="http://127.0.0.1:8099",
                )

            with pytest.raises(InvalidServiceConfigError):
                register_service(
                    session,
                    service_name="bad-mode-svc",
                    base_url="http://127.0.0.1:8099",
                    mode="production",
                )

            audit = session.scalar(
                select(AuditEvent).where(
                    AuditEvent.action == "SERVICE_REGISTER",
                    AuditEvent.target == custom_name,
                )
            )
            assert audit is not None
            assert audit.outcome == "SUCCESS"
            assert audit.request_id == "req_reg_test_01"

            session.delete(created)
            session.commit()
    finally:
        manager.dispose()


@pytest.mark.anyio
async def test_service_registry_api_endpoints(
    make_gateway_app,
    viewer_headers,
) -> None:
    """Verify GET /api/v1/services and GET /api/v1/services/{service_name}."""
    app, doc_client = make_gateway_app()
    async with doc_client, httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        list_resp = await client.get(
            "/api/v1/services",
            headers={**viewer_headers, "X-Request-ID": "req_svc_list_01"},
        )
        detail_resp = await client.get(
            "/api/v1/services/risk-ai",
            headers={**viewer_headers, "X-Request-ID": "req_svc_detail_01"},
        )
        missing_resp = await client.get(
            "/api/v1/services/nonexistent-ai",
            headers={**viewer_headers, "X-Request-ID": "req_svc_missing_01"},
        )

    assert list_resp.status_code == 200
    list_body = list_resp.json()
    assert list_body["request_id"] == "req_svc_list_01"
    names = {item["service_name"] for item in list_body["data"]["services"]}
    assert {
        "document-intelligence",
        "risk-ai",
        "voice-ai",
        "agentic-workflow",
    }.issubset(names)

    assert detail_resp.status_code == 200
    detail_body = detail_resp.json()
    assert detail_body["data"]["service_name"] == "risk-ai"
    assert detail_body["data"]["mode"] == "mock"
    assert detail_body["data"]["enabled"] is True

    assert missing_resp.status_code == 404
    assert missing_resp.json()["errors"][0]["code"] == "SERVICE_NOT_FOUND"


@pytest.mark.anyio
async def test_service_disable_blocks_invocation_and_persists_audit(
    make_gateway_app,
    synthetic_risk_payload,
    operator_headers,
) -> None:
    """Disabling a service blocks invocation (503) and records failed run/step and audit event."""
    app, doc_client = make_gateway_app()
    manager: DatabaseManager = app.state.db_manager

    with manager.session_scope() as session:
        set_service_enabled(session, "risk-ai", enabled=False, request_id="req_disable_test")

    try:
        async with doc_client, httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        ) as client:
            blocked_resp = await client.post(
                "/api/v1/risk/evaluate",
                json=synthetic_risk_payload,
                headers={**operator_headers, "X-Request-ID": "req_blocked_risk_01"},
            )
            health_resp = await client.get("/api/v1/health")

        assert blocked_resp.status_code == 503
        blocked_body = blocked_resp.json()
        assert blocked_body["status"] == "error"
        assert blocked_body["errors"][0]["code"] == "SERVICE_DISABLED"
        run_id = blocked_body["metadata"]["run_id"]
        assert run_id.startswith("run_")

        assert health_resp.status_code == 200
        assert health_resp.json()["data"]["platform_status"] == "degraded"
        assert (
            health_resp.json()["data"]["dependencies"]["risk-ai"]["error_code"]
            == "SERVICE_DISABLED"
        )

        with manager.session_scope() as session:
            audit = session.scalar(
                select(AuditEvent).where(
                    AuditEvent.request_id == "req_blocked_risk_01",
                    AuditEvent.run_id == run_id,
                )
            )
            assert audit is not None
            assert audit.outcome == "BLOCKED"
            assert audit.target == "risk-ai"
    finally:
        with manager.session_scope() as session:
            set_service_enabled(session, "risk-ai", enabled=True, request_id="req_reenable_test")


@pytest.mark.anyio
async def test_adapter_uses_registry_configuration_from_postgresql(
    make_gateway_app,
    synthetic_voice_payload,
    operator_headers,
) -> None:
    """Adapter reads base_url and mode dynamically from PostgreSQL Service Registry."""
    import asyncio
    import json

    received_paths: list[str] = []

    async def _handle_client(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        raw = await reader.read(4096)
        first_line = raw.decode("utf-8", errors="ignore").splitlines()[0]
        received_paths.append(first_line.split(" ")[1])
        payload = json.dumps(
            {
                "request_id": "req_registry_cfg_01",
                "service": "voice-ai-mock",
                "api_version": "v1",
                "status": "success",
                "data": {
                    "session_id": "syn_sess_001",
                    "language": "hi",
                    "channel": "text",
                    "response_text": "Mock reply from dynamic registry URL",
                    "intent_detected": "synthetic_case_status_faq",
                    "warnings": [],
                    "synthetic_data": True,
                    "service_mode": "mock",
                },
                "errors": [],
                "metadata": {"mode": "mock", "synthetic": True},
            }
        ).encode("utf-8")
        headers = (
            "HTTP/1.1 200 OK\r\n"
            "Content-Type: application/json\r\n"
            f"Content-Length: {len(payload)}\r\n"
            "Connection: close\r\n\r\n"
        ).encode("ascii")
        writer.write(headers + payload)
        await writer.drain()
        writer.close()
        await writer.wait_closed()

    server = await asyncio.start_server(_handle_client, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]

    app, doc_client = make_gateway_app(override_adapters=False)
    manager: DatabaseManager = app.state.db_manager

    with manager.session_scope() as session:
        update_service_config(
            session,
            "voice-ai",
            base_url=f"http://127.0.0.1:{port}",
            mode="real",
            request_id="req_cfg_override_01",
        )

    try:
        async with server, doc_client, httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        ) as client:
            real_resp = await client.post(
                "/api/v1/voice/assist",
                json=synthetic_voice_payload,
                headers={**operator_headers, "X-Request-ID": "req_registry_cfg_01"},
            )
            assert real_resp.status_code == 502
            assert real_resp.json()["errors"][0]["code"] == "MODE_MISMATCH"
            assert real_resp.json()["metadata"]["mode"] == "real"

            with manager.session_scope() as session:
                update_service_config(
                    session,
                    "voice-ai",
                    mode="mock",
                    request_id="req_cfg_override_02",
                )

            mock_resp = await client.post(
                "/api/v1/voice/assist",
                json=synthetic_voice_payload,
                headers={**operator_headers, "X-Request-ID": "req_registry_cfg_02"},
            )
            assert mock_resp.status_code == 200
            assert mock_resp.json()["data"]["response_text"] == "Mock reply from dynamic registry URL"

        assert received_paths == ["/api/v1/assist", "/api/v1/assist"]
    finally:
        with manager.session_scope() as session:
            update_service_config(
                session,
                "voice-ai",
                base_url="http://127.0.0.1:8003",
                mode="mock",
                request_id="req_cfg_restore_01",
            )


@pytest.mark.anyio
async def test_run_step_and_audit_persistence_and_runs_endpoints(
    make_gateway_app,
    synthetic_extract_payload,
    operator_headers,
) -> None:
    """Successful and failed service calls persist runs, steps, and audit events without raw docs."""
    secret_marker = "SYNTHETIC_DOC_BODY_NEVER_IN_DB"
    payload = dict(synthetic_extract_payload)
    payload["content"] = f"applicant: Test\nnote: {secret_marker}"

    app, doc_client = make_gateway_app()
    async with doc_client, httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        ok_resp = await client.post(
            "/api/v1/documents/extract",
            json=payload,
            headers={**operator_headers, "X-Request-ID": "req_persist_ok_01"},
        )
        run_id = ok_resp.json()["metadata"]["run_id"]

        runs_resp = await client.get("/api/v1/runs?limit=10&offset=0", headers=operator_headers)
        detail_resp = await client.get(f"/api/v1/runs/{run_id}", headers=operator_headers)
        missing_run = await client.get("/api/v1/runs/run_does_not_exist", headers=operator_headers)

    assert ok_resp.status_code == 200
    assert runs_resp.status_code == 200
    assert any(r["run_id"] == run_id for r in runs_resp.json()["data"]["runs"])

    assert detail_resp.status_code == 200
    detail = detail_resp.json()["data"]
    assert detail["run_id"] == run_id
    assert detail["request_id"] == "req_persist_ok_01"
    assert detail["overall_status"] == "COMPLETED"
    assert detail["current_state"] == "DOCUMENT_SERVICE_COMPLETE"
    assert len(detail["steps"]) == 1
    step = detail["steps"][0]
    assert step["service_name"] == "document-intelligence"
    assert step["status"] == "SUCCEEDED"
    assert step["error_code"] is None
    assert secret_marker not in (step["output_summary"] or "")

    assert missing_run.status_code == 404
    assert missing_run.json()["errors"][0]["code"] == "RUN_NOT_FOUND"

    manager: DatabaseManager = app.state.db_manager
    with manager.session_scope() as session:
        audit = session.scalar(
            select(AuditEvent).where(
                AuditEvent.run_id == run_id,
                AuditEvent.action == "SERVICE_INVOCATION",
            )
        )
        assert audit is not None
        assert audit.outcome == "SUCCESS"
        assert audit.request_id == "req_persist_ok_01"


@pytest.mark.anyio
async def test_failed_downstream_call_persists_error_code(
    make_gateway_app,
    synthetic_extract_payload,
    operator_headers,
) -> None:
    """Downstream timeout persists FAILED WorkflowRun, WorkflowStep with error_code, and AuditEvent."""

    def _timeout(req: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timeout", request=req)

    app, doc_client = make_gateway_app(transport=httpx.MockTransport(_timeout))
    async with doc_client, httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        fail_resp = await client.post(
            "/api/v1/documents/extract",
            json=synthetic_extract_payload,
            headers={**operator_headers, "X-Request-ID": "req_persist_fail_01"},
        )

    assert fail_resp.status_code == 504
    run_id = fail_resp.json()["metadata"]["run_id"]

    manager: DatabaseManager = app.state.db_manager
    with manager.session_scope() as session:
        run = session.scalar(select(WorkflowRun).where(WorkflowRun.run_id == run_id))
        step = session.scalar(select(WorkflowStep).where(WorkflowStep.run_id == run_id))
        audit = session.scalar(select(AuditEvent).where(AuditEvent.run_id == run_id))
        assert run is not None and run.overall_status == "FAILED"
        assert step is not None and step.error_code == "SERVICE_TIMEOUT"
        assert audit is not None and audit.outcome == "FAILED"


@pytest.mark.anyio
async def test_database_failure_returns_controlled_error_without_leaking_secrets(
    make_gateway_app,
    viewer_headers,
) -> None:
    """Database outage returns 503 DATABASE_ERROR envelope without exposing connection strings."""
    app, doc_client = make_gateway_app()

    def _broken_db():
        raise DatabaseOperationError()

    app.dependency_overrides[get_db] = _broken_db

    async with doc_client, httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        resp = await client.get(
            "/api/v1/services",
            headers={**viewer_headers, "X-Request-ID": "req_db_fail_01"},
        )

    assert resp.status_code == 503
    body = resp.json()
    assert body["status"] == "error"
    assert body["errors"][0]["code"] == "DATABASE_ERROR"
    assert "postgresql" not in resp.text.lower()
    assert "5432" not in resp.text
