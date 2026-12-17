"""Phase 6C integration tests for mode selection persistence, RBAC, and no-fallback safety."""

import asyncio

import httpx
import pytest
from sqlalchemy import select

from app.adapters.document_ai import DocumentAIAdapter
from app.api.v1.deps import get_document_ai_adapter
from app.core.config import Settings
from app.db.init_db import init_database
from app.db.models import AuditEvent
from app.db.session import DatabaseManager
from app.main import create_app
from app.services.lifecycle import ServiceLifecycleManager, ServiceRuntimeSpec
from app.services.registry import update_service_config
from mock_services.document_ai_mock import app as mock_document_ai_app


class _StubPopen:
    def __init__(self, pid: int) -> None:
        self.pid = pid
        self._rc: int | None = None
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
    specs: dict[str, ServiceRuntimeSpec] = {}
    ports = {
        "document-intelligence": 8011,
        "risk-ai": 8012,
        "voice-ai": 8013,
        "agentic-workflow": 8014,
    }
    for name, port in ports.items():
        specs[name] = ServiceRuntimeSpec(
            service_name=name,
            python_executable="python",
            working_directory=".",
            module="service_wrappers.p1_document_wrapper:app",
            host="127.0.0.1",
            port=port,
            health_path="/health",
            startup_timeout_seconds=0.5,
            poll_interval_seconds=0.05,
            stop_timeout_seconds=0.2,
            env={},
        )
    return specs


@pytest.mark.anyio
async def test_admin_mode_selection_rbac_validation_and_managed_stop(
    test_settings: Settings,
    admin_headers,
    operator_headers,
    viewer_headers,
) -> None:
    app = create_app(custom_settings=test_settings)
    init_database(app.state.db_manager, test_settings)
    db_manager: DatabaseManager = app.state.db_manager
    proc = _StubPopen(8801)
    app.state.lifecycle_manager = ServiceLifecycleManager(
        test_settings,
        catalog=_catalog_801x(),
        popen_factory=lambda args, cwd, env: proc,
        port_in_use_fn=lambda h, p: False,
        health_probe_fn=lambda s, r: asyncio.sleep(0, result=True),
    )

    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        ) as client:
            unauth = await client.patch(
                "/api/v1/services/document-intelligence/mode",
                json={"mode": "real"},
            )
            assert unauth.status_code == 401

            for hdrs in (viewer_headers, operator_headers):
                forbidden = await client.patch(
                    "/api/v1/services/document-intelligence/mode",
                    json={"mode": "real"},
                    headers=hdrs,
                )
                assert forbidden.status_code == 403

            bad_mode = await client.patch(
                "/api/v1/services/document-intelligence/mode",
                json={"mode": "hybrid"},
                headers=admin_headers,
            )
            assert bad_mode.status_code == 422

            missing = await client.patch(
                "/api/v1/services/nonexistent-service/mode",
                json={"mode": "real"},
                headers=admin_headers,
            )
            assert missing.status_code == 404

            # Switch to real, start managed wrapper, then switch back to mock (must stop managed proc)
            to_real = await client.patch(
                "/api/v1/services/document-intelligence/mode",
                json={"mode": "real"},
                headers={**admin_headers, "X-Request-ID": "req_p6c_to_real"},
            )
            assert to_real.status_code == 200
            assert to_real.json()["data"]["mode"] == "real"
            assert to_real.json()["data"]["base_url"] == "http://127.0.0.1:8011"

            started = await client.post(
                "/api/v1/lifecycle/services/document-intelligence/start",
                headers=admin_headers,
            )
            assert started.status_code == 200
            assert proc.terminated is False

            to_mock = await client.patch(
                "/api/v1/services/document-intelligence/mode",
                json={"mode": "mock"},
                headers={**admin_headers, "X-Request-ID": "req_p6c_to_mock"},
            )
            assert to_mock.status_code == 200
            assert to_mock.json()["data"]["mode"] == "mock"
            assert to_mock.json()["data"]["base_url"] == test_settings.document_ai_base_url
            assert proc.terminated is True

        with db_manager.session_scope() as session:
            events = list(
                session.scalars(
                    select(AuditEvent).where(
                        AuditEvent.request_id.in_(["req_p6c_to_real", "req_p6c_to_mock"]),
                        AuditEvent.action == "SERVICE_MODE_UPDATE",
                    )
                ).all()
            )
            assert len(events) == 2
            assert all(e.actor_id is not None for e in events)
    finally:
        await app.state.lifecycle_manager.stop_all()
        with db_manager.session_scope() as session:
            update_service_config(
                session,
                "document-intelligence",
                base_url=test_settings.document_ai_base_url,
                mode="mock",
                request_id="req_p6c_cleanup",
            )
        db_manager.dispose()


@pytest.mark.anyio
async def test_mode_selection_persists_across_platform_restarts(
    test_settings: Settings,
    admin_headers,
    viewer_headers,
) -> None:
    first_app = create_app(custom_settings=test_settings)
    try:
        async with first_app.router.lifespan_context(first_app):
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=first_app),
                base_url="http://testserver",
            ) as client1:
                switched = await client1.patch(
                    "/api/v1/services/voice-ai/mode",
                    json={"mode": "real"},
                    headers=admin_headers,
                )
                assert switched.status_code == 200
                assert switched.json()["data"]["mode"] == "real"

        # Simulate full Project 5 restart (fresh app + lifespan startup seeding check)
        restarted_app = create_app(custom_settings=test_settings)
        try:
            async with restarted_app.router.lifespan_context(restarted_app):
                async with httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=restarted_app),
                    base_url="http://testserver",
                ) as client2:
                    detail = await client2.get(
                        "/api/v1/services/voice-ai",
                        headers=viewer_headers,
                    )
                    assert detail.status_code == 200
                    assert detail.json()["data"]["mode"] == "real"
                    assert detail.json()["data"]["base_url"] == "http://127.0.0.1:8013"
        finally:
            with restarted_app.state.db_manager.session_scope() as session:
                update_service_config(
                    session,
                    "voice-ai",
                    base_url=test_settings.voice_ai_base_url,
                    mode="mock",
                    request_id="req_p6c_reset_voice",
                )
            restarted_app.state.db_manager.dispose()
    finally:
        first_app.state.db_manager.dispose()


@pytest.mark.anyio
async def test_real_mode_rejects_mock_payload_without_silent_fallback(
    test_settings: Settings,
    admin_headers,
    operator_headers,
    synthetic_extract_payload,
) -> None:
    app = create_app(custom_settings=test_settings)
    init_database(app.state.db_manager, test_settings)
    db_manager: DatabaseManager = app.state.db_manager
    proc = _StubPopen(8901)
    app.state.lifecycle_manager = ServiceLifecycleManager(
        test_settings,
        catalog=_catalog_801x(),
        popen_factory=lambda args, cwd, env: proc,
        port_in_use_fn=lambda h, p: False,
        health_probe_fn=lambda s, r: asyncio.sleep(0, result=True),
    )

    # Adapter expects mode='real', but wire its transport to mock_document_ai_app (returns mode='mock')
    mock_client = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=mock_document_ai_app),
        base_url="http://127.0.0.1:8011",
    )
    app.dependency_overrides[get_document_ai_adapter] = lambda: DocumentAIAdapter(
        settings=test_settings,
        base_url="http://127.0.0.1:8011",
        mode="real",
        http_client=mock_client,
    )

    try:
        async with mock_client, httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        ) as client:
            await client.patch(
                "/api/v1/services/document-intelligence/mode",
                json={"mode": "real"},
                headers=admin_headers,
            )
            resp = await client.post(
                "/api/v1/documents/extract",
                json=synthetic_extract_payload,
                headers=operator_headers,
            )
            assert resp.status_code == 502
            assert resp.json()["errors"][0]["code"] == "MODE_MISMATCH"
    finally:
        await app.state.lifecycle_manager.stop_all()
        with db_manager.session_scope() as session:
            update_service_config(
                session,
                "document-intelligence",
                base_url=test_settings.document_ai_base_url,
                mode="mock",
                request_id="req_p6c_restore_doc",
            )
        db_manager.dispose()
