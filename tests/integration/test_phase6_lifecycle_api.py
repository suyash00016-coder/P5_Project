"""Phase 6B integration tests against finai_platform_test PostgreSQL database."""

import asyncio

import httpx
import pytest
from sqlalchemy import select

from app.adapters.agentic_workflow import AgenticWorkflowAdapter
from app.adapters.document_ai import DocumentAIAdapter
from app.adapters.risk_ai import RiskAIAdapter
from app.adapters.voice_ai import VoiceAIAdapter
from app.api.v1.deps import (
    get_agentic_workflow_adapter,
    get_document_ai_adapter,
    get_risk_ai_adapter,
    get_voice_ai_adapter,
)
from app.core.config import Settings
from app.db.init_db import init_database
from app.db.models import AuditEvent
from app.db.session import DatabaseManager
from app.main import create_app
from app.services.lifecycle import ServiceLifecycleManager, ServiceRuntimeSpec
from app.services.registry import set_service_enabled, update_service_config
from mock_services.agentic_workflow_mock import app as mock_agentic_workflow_app
from mock_services.document_ai_mock import app as mock_document_ai_app
from mock_services.risk_ai_mock import app as mock_risk_ai_app
from mock_services.voice_ai_mock import app as mock_voice_ai_app


class _StubPopen:
    def __init__(self, pid: int, *, crash_immediately: bool = False) -> None:
        self.pid = pid
        self._rc: int | None = 1 if crash_immediately else None
        self.terminated = False

    def poll(self) -> int | None:
        return self._rc

    def terminate(self) -> None:
        self.terminated = True
        self._rc = 0

    def kill(self) -> None:
        self._rc = -9

    def wait(self, timeout: float | None = None) -> int:
        if self._rc is None:
            self._rc = 0
        return self._rc


def _catalog_801x() -> dict[str, ServiceRuntimeSpec]:
    return {
        "document-intelligence": ServiceRuntimeSpec(
            service_name="document-intelligence",
            python_executable="python",
            working_directory=".",
            module="service_wrappers.p1_document_wrapper:app",
            host="127.0.0.1",
            port=8011,
            health_path="/health",
            startup_timeout_seconds=0.5,
            poll_interval_seconds=0.05,
            stop_timeout_seconds=0.2,
            env={},
        ),
        "risk-ai": ServiceRuntimeSpec(
            service_name="risk-ai",
            python_executable="python",
            working_directory=".",
            module="service_wrappers.p2_risk_wrapper:app",
            host="127.0.0.1",
            port=8012,
            health_path="/health",
            startup_timeout_seconds=0.5,
            poll_interval_seconds=0.05,
            stop_timeout_seconds=0.2,
            env={},
        ),
        "voice-ai": ServiceRuntimeSpec(
            service_name="voice-ai",
            python_executable="python",
            working_directory=".",
            module="service_wrappers.p3_voice_wrapper:app",
            host="127.0.0.1",
            port=8013,
            health_path="/health",
            startup_timeout_seconds=0.5,
            poll_interval_seconds=0.05,
            stop_timeout_seconds=0.2,
            env={},
        ),
        "agentic-workflow": ServiceRuntimeSpec(
            service_name="agentic-workflow",
            python_executable="python",
            working_directory=".",
            module="service_wrappers.p4_agentic_wrapper:app",
            host="127.0.0.1",
            port=8014,
            health_path="/health",
            startup_timeout_seconds=0.5,
            poll_interval_seconds=0.05,
            stop_timeout_seconds=0.2,
            env={},
        ),
    }


@pytest.mark.anyio
async def test_lifecycle_rbac_and_no_secret_or_path_exposure(
    make_gateway_app,
    admin_headers,
    operator_headers,
    viewer_headers,
) -> None:
    app, doc_client = make_gateway_app()
    spawned: list[_StubPopen] = []
    app.state.lifecycle_manager = ServiceLifecycleManager(
        app.dependency_overrides[list(app.dependency_overrides.keys())[0]]()
        if False
        else Settings(app_env="test", jwt_secret_key="x" * 32),
        catalog=_catalog_801x(),
        popen_factory=lambda args, cwd, env: spawned.append(_StubPopen(7100 + len(spawned))) or spawned[-1],
        port_in_use_fn=lambda h, p: False,
        health_probe_fn=lambda s, r: asyncio.sleep(0, result=True),
    )

    async with doc_client, httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        unauth = await client.get("/api/v1/lifecycle/services")
        assert unauth.status_code == 401

        for hdrs in (viewer_headers, operator_headers, admin_headers):
            listed = await client.get("/api/v1/lifecycle/services", headers=hdrs)
            assert listed.status_code == 200
            raw_text = listed.text
            assert "python_executable" not in raw_text
            assert "working_directory" not in raw_text
            assert "JWT_SECRET_KEY" not in raw_text

        for hdrs in (viewer_headers, operator_headers):
            denied_start = await client.post(
                "/api/v1/lifecycle/services/document-intelligence/start",
                headers=hdrs,
            )
            assert denied_start.status_code == 403
            denied_stop = await client.post(
                "/api/v1/lifecycle/services/document-intelligence/stop",
                headers=hdrs,
            )
            assert denied_stop.status_code == 403

        started = await client.post(
            "/api/v1/lifecycle/services/document-intelligence/start",
            headers={**admin_headers, "X-Request-ID": "req_lc_admin_start"},
        )
        assert started.status_code == 200
        assert started.json()["data"]["state"] == "RUNNING"
        assert started.json()["data"]["managed_by_platform"] is True

        stopped = await client.post(
            "/api/v1/lifecycle/services/document-intelligence/stop",
            headers={**admin_headers, "X-Request-ID": "req_lc_admin_stop"},
        )
        assert stopped.status_code == 200
        assert stopped.json()["data"]["state"] == "STOPPED"

    manager: DatabaseManager = app.state.db_manager
    with manager.session_scope() as session:
        events = list(
            session.scalars(
                select(AuditEvent).where(
                    AuditEvent.request_id.in_(["req_lc_admin_start", "req_lc_admin_stop"])
                )
            ).all()
        )
        actions = {e.action for e in events}
        assert "SERVICE_START" in actions
        assert "SERVICE_STOP" in actions


@pytest.mark.anyio
async def test_workflow_selective_startup_omits_p3_when_no_voice_query(
    test_settings: Settings,
    operator_headers,
    synthetic_extract_payload,
) -> None:
    app = create_app(custom_settings=test_settings)
    init_database(app.state.db_manager, test_settings)
    db_manager: DatabaseManager = app.state.db_manager
    started_services: list[str] = []
    procs: list[_StubPopen] = []

    def popen_factory(args, cwd, env):
        # args[3] is module name
        started_services.append(args[3])
        p = _StubPopen(7200 + len(procs))
        procs.append(p)
        return p

    app.state.lifecycle_manager = ServiceLifecycleManager(
        test_settings,
        catalog=_catalog_801x(),
        popen_factory=popen_factory,
        port_in_use_fn=lambda h, p: False,
        health_probe_fn=lambda s, r: asyncio.sleep(0, result=True),
    )

    # Set all 4 registry records to real mode on 8011..8014, backed by in-process mock adapters
    # whose data payloads simulate real-mode downstream envelopes cleanly.
    doc_client = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=mock_document_ai_app),
        base_url="http://127.0.0.1:8011",
    )
    risk_client = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=mock_risk_ai_app),
        base_url="http://127.0.0.1:8012",
    )
    voice_client = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=mock_voice_ai_app),
        base_url="http://127.0.0.1:8013",
    )
    wf_client = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=mock_agentic_workflow_app),
        base_url="http://127.0.0.1:8014",
    )
    app.dependency_overrides[get_document_ai_adapter] = lambda: DocumentAIAdapter(
        settings=test_settings, base_url="http://127.0.0.1:8011", mode="mock", http_client=doc_client
    )
    app.dependency_overrides[get_risk_ai_adapter] = lambda: RiskAIAdapter(
        settings=test_settings, base_url="http://127.0.0.1:8012", mode="mock", http_client=risk_client
    )
    app.dependency_overrides[get_voice_ai_adapter] = lambda: VoiceAIAdapter(
        settings=test_settings, base_url="http://127.0.0.1:8013", mode="mock", http_client=voice_client
    )
    app.dependency_overrides[get_agentic_workflow_adapter] = lambda: AgenticWorkflowAdapter(
        settings=test_settings, base_url="http://127.0.0.1:8014", mode="mock", http_client=wf_client
    )

    real_urls = {
        "document-intelligence": "http://127.0.0.1:8011",
        "risk-ai": "http://127.0.0.1:8012",
        "voice-ai": "http://127.0.0.1:8013",
        "agentic-workflow": "http://127.0.0.1:8014",
    }
    try:
        with db_manager.session_scope() as session:
            for name, url in real_urls.items():
                update_service_config(session, name, base_url=url, mode="real", request_id="req_p6_real")

        async with doc_client, risk_client, voice_client, wf_client, httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        ) as client:
            payload_no_voice = {
                "workflow_type": "synthetic_onboarding_case",
                "case_reference": "CASE-001",
                "document": synthetic_extract_payload,
                "risk_features": {
                    "monthly_synthetic_obligations": 1200.0,
                    "synthetic_credit_utilization": 0.25,
                    "synthetic_history_months": 36,
                    "requested_synthetic_amount": 15000.0,
                    "currency": "SYN",
                },
                "summary_notes": "Synthetic onboarding workflow verification run.",
                "require_human_review": True,
            }
            resp1 = await client.post(
                "/api/v1/orchestrator/workflows",
                json=payload_no_voice,
                headers=operator_headers,
            )
            assert resp1.status_code == 201
            assert set(started_services) == {
                "service_wrappers.p1_document_wrapper:app",
                "service_wrappers.p2_risk_wrapper:app",
                "service_wrappers.p4_agentic_wrapper:app",
            }

            # Now launch with voice_query -> P3 starts on demand
            payload_with_voice = {
                **payload_no_voice,
                "voice_query": {
                    "session_id": "syn_sess_p6_001",
                    "query_text": "What is EMI?",
                    "language": "en",
                    "channel": "text",
                },
            }
            resp2 = await client.post(
                "/api/v1/orchestrator/workflows",
                json=payload_with_voice,
                headers=operator_headers,
            )
            assert resp2.status_code == 201
            assert "service_wrappers.p3_voice_wrapper:app" in started_services
    finally:
        await app.state.lifecycle_manager.stop_all()
        with db_manager.session_scope() as session:
            defaults = {
                "document-intelligence": test_settings.document_ai_base_url,
                "risk-ai": test_settings.risk_ai_base_url,
                "voice-ai": test_settings.voice_ai_base_url,
                "agentic-workflow": test_settings.agentic_workflow_base_url,
            }
            for name, url in defaults.items():
                update_service_config(session, name, base_url=url, mode="mock", request_id="req_p6_reset")
        db_manager.dispose()


@pytest.mark.anyio
async def test_direct_endpoint_real_mode_autostart_no_mock_fallback_and_disabled_blocked(
    test_settings: Settings,
    operator_headers,
    synthetic_extract_payload,
) -> None:
    app = create_app(custom_settings=test_settings)
    init_database(app.state.db_manager, test_settings)
    db_manager: DatabaseManager = app.state.db_manager

    # Configure real mode where startup health check FAILS -> must NOT fall back to mock
    failing_proc = _StubPopen(7301, crash_immediately=True)
    app.state.lifecycle_manager = ServiceLifecycleManager(
        test_settings,
        catalog=_catalog_801x(),
        popen_factory=lambda args, cwd, env: failing_proc,
        port_in_use_fn=lambda h, p: False,
        health_probe_fn=lambda s, r: asyncio.sleep(0, result=False),
    )

    try:
        with db_manager.session_scope() as session:
            update_service_config(
                session,
                "document-intelligence",
                base_url="http://127.0.0.1:8011",
                mode="real",
                request_id="req_p6_fail_setup",
            )

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        ) as client:
            failed = await client.post(
                "/api/v1/documents/extract",
                json=synthetic_extract_payload,
                headers={**operator_headers, "X-Request-ID": "req_p6_real_fail"},
            )
            assert failed.status_code == 503
            assert failed.json()["errors"][0]["code"] == "LIFECYCLE_STARTUP_FAILED"
            assert failed.json()["metadata"]["run_id"].startswith("run_")

            # Disabled service must remain blocked without attempting startup
            with db_manager.session_scope() as session:
                set_service_enabled(session, "document-intelligence", enabled=False, request_id="req_p6_disable")

            disabled = await client.post(
                "/api/v1/documents/extract",
                json=synthetic_extract_payload,
                headers=operator_headers,
            )
            assert disabled.status_code == 503
            assert disabled.json()["errors"][0]["code"] == "SERVICE_DISABLED"
    finally:
        await app.state.lifecycle_manager.stop_all()
        with db_manager.session_scope() as session:
            set_service_enabled(session, "document-intelligence", enabled=True, request_id="req_p6_enable")
            update_service_config(
                session,
                "document-intelligence",
                base_url=test_settings.document_ai_base_url,
                mode="mock",
                request_id="req_p6_restore",
            )
        db_manager.dispose()


@pytest.mark.anyio
async def test_fastapi_lifespan_shutdown_cleans_up_managed_processes(
    test_settings: Settings,
) -> None:
    app = create_app(custom_settings=test_settings)
    proc = _StubPopen(7401)
    app.state.lifecycle_manager = ServiceLifecycleManager(
        test_settings,
        catalog=_catalog_801x(),
        popen_factory=lambda args, cwd, env: proc,
        port_in_use_fn=lambda h, p: False,
        health_probe_fn=lambda s, r: asyncio.sleep(0, result=True),
    )

    async with app.router.lifespan_context(app):
        started = await app.state.lifecycle_manager.start_service(
            "risk-ai", request_id="req_lifespan_start"
        )
        assert started.state == "RUNNING"
        assert proc.terminated is False

    # Exiting lifespan stops the managed child automatically
    assert proc.terminated is True


@pytest.mark.anyio
async def test_mock_mode_skips_autostart_and_crash_detection_audits(
    test_settings: Settings,
    admin_headers,
    operator_headers,
    synthetic_extract_payload,
) -> None:
    app = create_app(custom_settings=test_settings)
    init_database(app.state.db_manager, test_settings)
    db_manager: DatabaseManager = app.state.db_manager
    spawn_calls: list[str] = []
    proc = _StubPopen(7501)

    def popen_factory(args, cwd, env):
        spawn_calls.append(args[3])
        return proc

    app.state.lifecycle_manager = ServiceLifecycleManager(
        test_settings,
        catalog=_catalog_801x(),
        popen_factory=popen_factory,
        port_in_use_fn=lambda h, p: False,
        health_probe_fn=lambda s, r: asyncio.sleep(0, result=True),
    )

    doc_client = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=mock_document_ai_app),
        base_url=test_settings.document_ai_base_url,
    )
    app.dependency_overrides[get_document_ai_adapter] = lambda: DocumentAIAdapter(
        settings=test_settings,
        base_url=test_settings.document_ai_base_url,
        mode="mock",
        http_client=doc_client,
    )

    try:
        async with doc_client, httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        ) as client:
            # In mock mode, calling the endpoint does NOT spawn any real wrapper
            mock_resp = await client.post(
                "/api/v1/documents/extract",
                json=synthetic_extract_payload,
                headers=operator_headers,
            )
            assert mock_resp.status_code == 200
            assert spawn_calls == []

            # Start real process, simulate unexpected crash, verify UNAVAILABLE & audit event
            start_resp = await client.post(
                "/api/v1/lifecycle/services/risk-ai/start",
                headers={**admin_headers, "X-Request-ID": "req_crash_start"},
            )
            assert start_resp.status_code == 200
            proc._rc = 139

            status_resp = await client.get(
                "/api/v1/lifecycle/services/risk-ai",
                headers={**admin_headers, "X-Request-ID": "req_crash_check"},
            )
            assert status_resp.status_code == 200
            assert status_resp.json()["data"]["state"] == "UNAVAILABLE"

        with db_manager.session_scope() as session:
            crash_event = session.scalar(
                select(AuditEvent).where(
                    AuditEvent.request_id == "req_crash_check",
                    AuditEvent.action == "SERVICE_CRASH_DETECTED",
                )
            )
            assert crash_event is not None
            assert crash_event.target == "risk-ai"
            assert crash_event.outcome == "CRASHED"
    finally:
        await app.state.lifecycle_manager.stop_all()
        db_manager.dispose()

