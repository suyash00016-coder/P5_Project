"""Phase 7 integration tests connecting Streamlit UI/client directly to Project 5 FastAPI."""

import asyncio
import secrets
import time

import httpx
from fastapi.testclient import TestClient
from streamlit.testing.v1 import AppTest

from app.core.config import Settings
from app.services.lifecycle import ServiceLifecycleManager, ServiceRuntimeSpec
from app.services.registry import update_service_config
from app.services.user_service import create_user
from ui.client import FinAIPlatformClient
from ui.config import UISettings
from ui.views.documents import build_document_payload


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
    return {
        name: ServiceRuntimeSpec(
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
        for name, port in (
            ("document-intelligence", 8011),
            ("risk-ai", 8012),
            ("voice-ai", 8013),
            ("agentic-workflow", 8014),
        )
    }


def _seed_login_user(app, role: str) -> tuple[str, str]:
    username = f"ui_{role}_{secrets.token_hex(4)}"
    password = secrets.token_urlsafe(14)
    with app.state.db_manager.session_scope() as session:
        create_user(
            session,
            username=username,
            email=f"{username}@synthetic.local",
            password=password,
            role=role,  # type: ignore[arg-type]
            request_id="req_ui_seed_user",
        )
    return username, password


def test_streamlit_apptest_login_role_navigation_expiry_and_logout(make_gateway_app) -> None:
    app, _doc_client = make_gateway_app()
    admin_user, admin_pass = _seed_login_user(app, "admin")
    viewer_user, viewer_pass = _seed_login_user(app, "viewer")

    with TestClient(app) as tc:
        ui_client = FinAIPlatformClient(UISettings(), http_client=tc)

        # 1. Admin logs in through Streamlit UI -> sees full navigation including Service Monitoring
        at = AppTest.from_file("ui/app.py", default_timeout=15)
        at.session_state["_injected_client"] = ui_client
        at.run()
        assert len(at.text_input) == 2  # Sign-in form

        at.text_input[0].input(admin_user)
        at.text_input[1].input(admin_pass)
        at.button[0].click()
        at.run()

        assert at.session_state["auth_token"] is not None
        assert at.session_state["user_info"]["role"] == "admin"
        assert len(at.sidebar.radio) == 1
        assert "Service Monitoring" in at.sidebar.radio[0].options
        assert "AI Assistant" in at.sidebar.radio[0].options

        # Logout clears credentials cleanly and returns to Sign In
        at.sidebar.button[0].click()
        at.run()
        assert at.session_state["auth_token"] is None
        assert len(at.text_input) == 2

        # 2. Viewer logs in -> sees inspection pages only, not AI execution screens
        at.text_input[0].input(viewer_user)
        at.text_input[1].input(viewer_pass)
        at.button[0].click()
        at.run()

        assert at.session_state["user_info"]["role"] == "viewer"
        viewer_nav = at.sidebar.radio[0].options
        assert "Workflow Management" in viewer_nav
        assert "Human Review" in viewer_nav
        assert "Service Monitoring" in viewer_nav
        assert "AI Assistant" not in viewer_nav

        # 3. Expired token forces clean re-authentication notice
        at.session_state["auth_expires_at"] = time.time() - 5.0
        at.run()
        assert at.session_state["auth_token"] is None
        assert "expired" in (at.session_state["auth_notice"] or "").lower()


def test_ui_client_end_to_end_ai_workflows_review_and_monitoring(
    make_gateway_app,
    test_settings: Settings,
) -> None:
    app, _doc_client = make_gateway_app()
    admin_user, admin_pass = _seed_login_user(app, "admin")
    op_user, op_pass = _seed_login_user(app, "operator")
    viewer_user, viewer_pass = _seed_login_user(app, "viewer")

    app.state.lifecycle_manager = ServiceLifecycleManager(
        test_settings,
        catalog=_catalog_801x(),
        popen_factory=lambda args, cwd, env: _StubPopen(9101),
        port_in_use_fn=lambda h, p: False,
        health_probe_fn=lambda s, r: asyncio.sleep(0, result=True),
    )

    with TestClient(app) as tc:
        client = FinAIPlatformClient(UISettings(), http_client=tc)

        admin_tok = client.login(admin_user, admin_pass).data["access_token"]
        op_tok = client.login(op_user, op_pass).data["access_token"]
        viewer_tok = client.login(viewer_user, viewer_pass).data["access_token"]

        # 1. Document upload (PDF & TXT) via /api/v1/documents/extract
        pdf_payload, err = build_document_payload(
            filename="synthetic_statement.pdf",
            raw_bytes=b"%PDF-1.4\nsynthetic content",
            document_type="synthetic_statement",
            document_id="syn_ui_pdf_1",
        )
        assert err is None and pdf_payload is not None
        doc_res = client.extract_document(op_tok, pdf_payload)
        assert doc_res.ok is True
        assert doc_res.data["document_id"] == "syn_ui_pdf_1"

        # 2. Risk evaluation via /api/v1/risk/evaluate
        risk_res = client.evaluate_risk(
            op_tok,
            {
                "case_id": "syn_ui_risk_1",
                "applicant_alias": "Synthetic Applicant Alpha",
                "monthly_synthetic_income": 6000.0,
                "monthly_synthetic_obligations": 1200.0,
                "synthetic_credit_utilization": 0.25,
                "synthetic_history_months": 36,
                "requested_synthetic_amount": 15000.0,
                "currency": "SYN",
            },
        )
        assert risk_res.ok is True
        assert 0.0 <= risk_res.data["educational_risk_score"] <= 100.0

        # 3. Voice assistance (Marathi) via /api/v1/voice/assist
        voice_res = client.assist_voice(
            op_tok,
            {
                "session_id": "syn_ui_sess_1",
                "query_text": "Synthetic FAQ query",
                "language": "mr",
                "channel": "text",
            },
        )
        assert voice_res.ok is True
        assert voice_res.data["language"] == "mr"

        # 4. Workflow launch (Operator) -> inspect (Viewer) -> Review RBAC (Viewer 403, Operator self-review 403, Admin APPROVE 200)
        wf_res = client.launch_workflow(
            op_tok,
            {
                "workflow_type": "synthetic_onboarding_case",
                "case_reference": "CASE-001",
                "document": {
                    "document_id": "syn_ui_wf_doc",
                    "document_type": "synthetic_statement",
                    "filename": "synthetic_stmt.txt",
                    "content_type": "text/plain",
                    "content": "applicant: Synthetic Applicant Alpha\nnote: ui test",
                },
                "risk_features": {
                    "monthly_synthetic_obligations": 1200.0,
                    "synthetic_credit_utilization": 0.25,
                    "synthetic_history_months": 36,
                    "requested_synthetic_amount": 15000.0,
                    "currency": "SYN",
                },
                "summary_notes": "Launched from Phase 7 UI integration test.",
                "require_human_review": True,
            },
        )
        assert wf_res.ok is True
        run_id = wf_res.data["run_id"]
        assert wf_res.data["current_state"] == "WAITING"

        # Viewer can inspect, cannot launch, cannot review
        assert client.get_workflow(viewer_tok, run_id).ok is True
        assert client.review_workflow(viewer_tok, run_id, decision="APPROVE").status_code == 403
        # Operator self-review blocked by Phase 5.1 RBAC
        assert client.review_workflow(op_tok, run_id, decision="APPROVE").status_code == 403

        # Admin approves cleanly
        approved = client.review_workflow(
            admin_tok, run_id, decision="APPROVE", notes="Verified via Phase 7 UI."
        )
        assert approved.ok is True
        assert approved.data["current_state"] == "COMPLETED"
        assert approved.data["reviewer_username"] == admin_user

        # 5. Service monitoring & mode switching RBAC (Admin vs Operator/Viewer)
        assert client.list_services(viewer_tok).ok is True
        assert client.list_lifecycle_services(viewer_tok).ok is True
        assert client.set_service_mode(op_tok, "document-intelligence", "real").status_code == 403
        assert client.start_service(viewer_tok, "document-intelligence").status_code == 403

        try:
            switched = client.set_service_mode(admin_tok, "document-intelligence", "real")
            assert switched.ok is True and switched.data["mode"] == "real"

            started = client.start_service(admin_tok, "document-intelligence")
            assert started.ok is True and started.data["state"] == "RUNNING"

            back = client.set_service_mode(admin_tok, "document-intelligence", "mock")
            assert back.ok is True and back.data["mode"] == "mock"
        finally:
            with app.state.db_manager.session_scope() as session:
                update_service_config(
                    session,
                    "document-intelligence",
                    base_url=test_settings.document_ai_base_url,
                    mode="mock",
                    request_id="req_p7_cleanup",
                )
