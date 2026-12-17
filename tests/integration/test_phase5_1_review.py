"""PostgreSQL integration tests for Phase 5.1 human review and workflow resume."""

import secrets

import httpx
import pytest
from sqlalchemy import select

from app.db.models import AuditEvent, WorkflowRun, WorkflowStep
from app.db.session import DatabaseManager, DatabaseOperationError, get_db
from mock_services.agentic_workflow_mock import app as mock_wf_app
from mock_services.document_ai_mock import app as mock_doc_app
from mock_services.risk_ai_mock import app as mock_risk_app


def _waiting_launch_payload(*, idempotency_key: str | None = None) -> dict[str, object]:
    ref = f"syn_rev_{secrets.token_hex(4)}"
    body: dict[str, object] = {
        "workflow_type": "synthetic_onboarding_case",
        "case_reference": ref,
        "document": {
            "document_id": f"doc_{ref}",
            "document_type": "synthetic_statement",
            "filename": "synthetic_review.txt",
            "content_type": "text/plain",
            "content": "applicant: Synthetic Review Subject\nperiod: 2026-06",
            "metadata": {"source": "phase5_1_test"},
        },
        "risk_features": {
            "monthly_synthetic_obligations": 1100.0,
            "synthetic_credit_utilization": 0.22,
            "synthetic_history_months": 36,
            "requested_synthetic_amount": 14000.0,
            "currency": "SYN",
        },
        "summary_notes": "Synthetic case awaiting human review",
        "require_human_review": True,
    }
    if idempotency_key is not None:
        body["idempotency_key"] = idempotency_key
    return body


@pytest.mark.anyio
async def test_approve_waiting_workflow_no_rerun_and_preserves_idempotency(
    make_gateway_app,
    operator_headers,
    admin_headers,
    viewer_headers,
    prepare_test_database,
) -> None:
    """Operator initiates WAITING workflow, Viewer inspects, Admin approves -> COMPLETED without rerunning steps."""
    service_calls = {"doc": 0, "risk": 0, "wf": 0}

    def _counting_transport(key: str, inner_app):
        asgi = httpx.ASGITransport(app=inner_app)

        class _Counting(httpx.AsyncBaseTransport):
            async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
                service_calls[key] += 1
                return await asgi.handle_async_request(request)

        return _Counting()

    app, doc_client = make_gateway_app(
        transport=_counting_transport("doc", mock_doc_app),
        risk_transport=_counting_transport("risk", mock_risk_app),
        workflow_transport=_counting_transport("wf", mock_wf_app),
    )
    idem_key = f"idem_rev_ok_{secrets.token_hex(4)}"
    payload = _waiting_launch_payload(idempotency_key=idem_key)

    async with doc_client, httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        launch = await client.post(
            "/api/v1/orchestrator/workflows",
            json=payload,
            headers=operator_headers,
        )
        assert launch.status_code == 201
        run_id = launch.json()["data"]["run_id"]
        assert launch.json()["data"]["current_state"] == "WAITING"
        assert service_calls == {"doc": 1, "risk": 1, "wf": 1}

        # Viewer can inspect WAITING workflow but cannot review
        view_wait = await client.get(
            f"/api/v1/orchestrator/workflows/{run_id}",
            headers=viewer_headers,
        )
        assert view_wait.status_code == 200
        assert view_wait.json()["data"]["current_state"] == "WAITING"

        viewer_review = await client.post(
            f"/api/v1/orchestrator/workflows/{run_id}/review",
            json={"decision": "APPROVE"},
            headers=viewer_headers,
        )
        assert viewer_review.status_code == 403

        # Unauthenticated cannot review
        unauth_review = await client.post(
            f"/api/v1/orchestrator/workflows/{run_id}/review",
            json={"decision": "APPROVE"},
        )
        assert unauth_review.status_code == 401

        # Operator cannot self-approve their own workflow
        self_approve = await client.post(
            f"/api/v1/orchestrator/workflows/{run_id}/review",
            json={"decision": "APPROVE", "notes": "Self approval attempt"},
            headers=operator_headers,
        )
        assert self_approve.status_code == 403
        assert self_approve.json()["errors"][0]["code"] == "SELF_REVIEW_FORBIDDEN"

        # Admin approves -> COMPLETED
        approve_resp = await client.post(
            f"/api/v1/orchestrator/workflows/{run_id}/review",
            json={"decision": "APPROVE", "notes": "Verified by reviewer"},
            headers={**admin_headers, "X-Request-ID": "req_rev_approve_01"},
        )
        assert approve_resp.status_code == 200
        approved = approve_resp.json()["data"]
        assert approved["current_state"] == "COMPLETED"
        assert approved["overall_status"] == "COMPLETED"
        assert approved["current_step"] is None
        assert approved["review_decision"] == "APPROVE"
        assert approved["reviewer_username"] == prepare_test_database["admin"]["username"]
        assert approved["reviewed_by"] == prepare_test_database["admin"]["id"]
        assert approved["reviewed_at"] is not None
        assert approved["consolidated_output"]["human_review"]["decision"] == "APPROVE"
        assert len(approved["steps"]) == 3

        # Verify NO downstream service steps were re-executed during review
        assert service_calls == {"doc": 1, "risk": 1, "wf": 1}

        # Duplicate / conflicting review rejected
        dup_review = await client.post(
            f"/api/v1/orchestrator/workflows/{run_id}/review",
            json={"decision": "REJECT", "notes": "Conflicting decision"},
            headers=admin_headers,
        )
        assert dup_review.status_code == 409
        assert dup_review.json()["errors"][0]["code"] == "DUPLICATE_REVIEW_DECISION"

        # Idempotency protection remains intact after review
        dup_launch = await client.post(
            "/api/v1/orchestrator/workflows",
            json=payload,
            headers=operator_headers,
        )
        assert dup_launch.status_code == 409
        assert dup_launch.json()["errors"][0]["code"] == "DUPLICATE_IDEMPOTENCY_KEY"

    manager: DatabaseManager = app.state.db_manager
    with manager.session_scope() as session:
        audit = session.scalar(
            select(AuditEvent).where(
                AuditEvent.run_id == run_id,
                AuditEvent.action == "WORKFLOW_REVIEW_APPROVE",
                AuditEvent.outcome == "SUCCESS",
            )
        )
        assert audit is not None
        assert audit.actor_id == prepare_test_database["admin"]["id"]
        assert audit.request_id == "req_rev_approve_01"


@pytest.mark.anyio
async def test_reject_waiting_workflow_transitions_to_rejected_with_reason(
    make_gateway_app,
    operator_headers,
    admin_headers,
    prepare_test_database,
) -> None:
    """Rejecting a WAITING workflow transitions to REJECTED with standardized reason and audit."""
    app, doc_client = make_gateway_app()
    async with doc_client, httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        launch = await client.post(
            "/api/v1/orchestrator/workflows",
            json=_waiting_launch_payload(),
            headers=operator_headers,
        )
        run_id = launch.json()["data"]["run_id"]

        reject_resp = await client.post(
            f"/api/v1/orchestrator/workflows/{run_id}/review",
            json={"decision": "REJECT", "notes": "Synthetic document mismatch"},
            headers={**admin_headers, "X-Request-ID": "req_rev_reject_01"},
        )
        assert reject_resp.status_code == 200
        rejected = reject_resp.json()["data"]
        assert rejected["current_state"] == "REJECTED"
        assert rejected["overall_status"] == "REJECTED"
        assert rejected["error_code"] == "HUMAN_REVIEW_REJECTED"
        assert rejected["error_message"] == "Synthetic document mismatch"
        assert rejected["review_decision"] == "REJECT"
        assert rejected["reviewer_username"] == prepare_test_database["admin"]["username"]

        # Duplicate decision after rejection fails with 409
        again = await client.post(
            f"/api/v1/orchestrator/workflows/{run_id}/review",
            json={"decision": "APPROVE"},
            headers=admin_headers,
        )
        assert again.status_code == 409
        assert again.json()["errors"][0]["code"] == "DUPLICATE_REVIEW_DECISION"

    manager: DatabaseManager = app.state.db_manager
    with manager.session_scope() as session:
        audit = session.scalar(
            select(AuditEvent).where(
                AuditEvent.run_id == run_id,
                AuditEvent.action == "WORKFLOW_REVIEW_REJECT",
            )
        )
        assert audit is not None
        assert audit.outcome == "REJECTED"


@pytest.mark.anyio
async def test_review_non_waiting_workflow_and_database_failure(
    make_gateway_app,
    operator_headers,
    admin_headers,
) -> None:
    """Reviewing a non-WAITING workflow returns 409; DB failure returns 503 DATABASE_ERROR."""
    app, doc_client = make_gateway_app()
    completed_payload = _waiting_launch_payload()
    completed_payload["require_human_review"] = False

    async with doc_client, httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        done = await client.post(
            "/api/v1/orchestrator/workflows",
            json=completed_payload,
            headers=operator_headers,
        )
        done_run_id = done.json()["data"]["run_id"]
        assert done.json()["data"]["current_state"] == "COMPLETED"

        bad_review = await client.post(
            f"/api/v1/orchestrator/workflows/{done_run_id}/review",
            json={"decision": "APPROVE"},
            headers=admin_headers,
        )
        assert bad_review.status_code == 409
        assert bad_review.json()["errors"][0]["code"] == "WORKFLOW_NOT_WAITING"

        # Database failure handling
        def _broken_db():
            raise DatabaseOperationError()

        app.dependency_overrides[get_db] = _broken_db
        db_fail = await client.post(
            f"/api/v1/orchestrator/workflows/{done_run_id}/review",
            json={"decision": "APPROVE"},
            headers=admin_headers,
        )
        assert db_fail.status_code == 503
        assert db_fail.json()["errors"][0]["code"] == "DATABASE_ERROR"
        assert "postgresql" not in db_fail.text.lower()
