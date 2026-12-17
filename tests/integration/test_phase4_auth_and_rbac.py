"""Integration tests for Phase 4 authentication, RBAC, user management, and admin bootstrap."""

import secrets
from datetime import timedelta

import httpx
import pytest
from sqlalchemy import select

from app.core.config import Settings
from app.core.security import create_access_token
from app.db.bootstrap_admin import bootstrap_initial_admin
from app.db.models import AuditEvent, User
from app.db.session import DatabaseManager


@pytest.mark.anyio
async def test_login_success_invalid_password_and_me_endpoint(
    make_gateway_app,
    prepare_test_database,
) -> None:
    """Valid login returns JWT without password_hash; bad password returns 401; /auth/me works."""
    op = prepare_test_database["operator"]
    app, doc_client = make_gateway_app()

    async with doc_client, httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        login_ok = await client.post(
            "/api/v1/auth/login",
            json={"username": op["username"], "password": op["password"]},
            headers={"X-Request-ID": "req_login_ok_01"},
        )
        login_bad = await client.post(
            "/api/v1/auth/login",
            json={"username": op["username"], "password": "wrong-password-123"},
            headers={"X-Request-ID": "req_login_bad_01"},
        )

        token = login_ok.json()["data"]["access_token"]
        me_resp = await client.get(
            "/api/v1/auth/me",
            headers={"Authorization": f"Bearer {token}", "X-Request-ID": "req_me_01"},
        )

    assert login_ok.status_code == 200
    assert "password_hash" not in login_ok.text
    assert login_ok.json()["data"]["token_type"] == "bearer"
    assert login_ok.json()["data"]["user"]["username"] == op["username"]

    assert login_bad.status_code == 401
    assert login_bad.json()["errors"][0]["code"] == "INVALID_CREDENTIALS"

    assert me_resp.status_code == 200
    assert me_resp.json()["data"]["role"] == "operator"
    assert "password_hash" not in me_resp.text


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("GET", "/api/v1/auth/me", None),
        ("GET", "/api/v1/users", None),
        ("POST", "/api/v1/users", {"username": "x", "email": "x@finai.test", "password": "StrongPassword123", "role": "viewer"}),
        ("GET", "/api/v1/audit-events", None),
        ("GET", "/api/v1/services", None),
        ("GET", "/api/v1/runs", None),
        ("POST", "/api/v1/documents/extract", {}),
        ("POST", "/api/v1/risk/evaluate", {}),
        ("POST", "/api/v1/voice/assist", {}),
        ("POST", "/api/v1/workflows/cases", {}),
    ],
)
async def test_unauthenticated_requests_return_401(
    make_gateway_app,
    method: str,
    path: str,
    body: dict | None,
) -> None:
    """All protected endpoints reject missing Bearer tokens with standardized 401."""
    app, doc_client = make_gateway_app()
    async with doc_client, httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        response = await client.request(method, path, json=body)

    assert response.status_code == 401
    assert response.headers.get("WWW-Authenticate") == "Bearer"
    assert response.json()["errors"][0]["code"] == "AUTHENTICATION_REQUIRED"


@pytest.mark.anyio
async def test_expired_and_invalid_tokens_rejected_with_401(
    make_gateway_app,
    prepare_test_database,
    test_settings: Settings,
) -> None:
    """Expired and malformed JWTs are rejected with 401."""
    op = prepare_test_database["operator"]
    expired_token, _ = create_access_token(
        user_id=int(op["id"]),
        username=str(op["username"]),
        role="operator",
        settings=test_settings,
        expires_delta=timedelta(seconds=-10),
    )

    app, doc_client = make_gateway_app()
    async with doc_client, httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        exp_resp = await client.get(
            "/api/v1/auth/me",
            headers={"Authorization": f"Bearer {expired_token}"},
        )
        bad_resp = await client.get(
            "/api/v1/auth/me",
            headers={"Authorization": "Bearer not.a.jwt"},
        )

    assert exp_resp.status_code == 401
    assert exp_resp.json()["errors"][0]["code"] == "TOKEN_EXPIRED"
    assert bad_resp.status_code == 401
    assert bad_resp.json()["errors"][0]["code"] == "INVALID_TOKEN"


@pytest.mark.anyio
async def test_rbac_matrix_for_admin_operator_and_viewer(
    make_gateway_app,
    admin_headers,
    operator_headers,
    viewer_headers,
    synthetic_extract_payload,
    synthetic_risk_payload,
    synthetic_voice_payload,
    synthetic_workflow_payload,
) -> None:
    """Verify exact role permissions across Admin, Operator, and Viewer."""
    app, doc_client = make_gateway_app()
    async with doc_client, httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        # Viewer can read services & runs, cannot run AI services, cannot access users/audit
        assert (await client.get("/api/v1/services", headers=viewer_headers)).status_code == 200
        assert (await client.get("/api/v1/runs", headers=viewer_headers)).status_code == 200
        for path, payload in (
            ("/api/v1/documents/extract", synthetic_extract_payload),
            ("/api/v1/risk/evaluate", synthetic_risk_payload),
            ("/api/v1/voice/assist", synthetic_voice_payload),
            ("/api/v1/workflows/cases", synthetic_workflow_payload),
        ):
            r = await client.post(path, json=payload, headers=viewer_headers)
            assert r.status_code == 403
            assert r.json()["errors"][0]["code"] == "FORBIDDEN"

        assert (await client.get("/api/v1/users", headers=viewer_headers)).status_code == 403
        assert (await client.get("/api/v1/audit-events", headers=viewer_headers)).status_code == 403

        # Operator can run all 4 AI services and view runs/services, cannot manage users/audit
        for path, payload in (
            ("/api/v1/documents/extract", synthetic_extract_payload),
            ("/api/v1/risk/evaluate", synthetic_risk_payload),
            ("/api/v1/voice/assist", synthetic_voice_payload),
            ("/api/v1/workflows/cases", synthetic_workflow_payload),
        ):
            r = await client.post(path, json=payload, headers=operator_headers)
            assert r.status_code == 200

        assert (await client.get("/api/v1/services", headers=operator_headers)).status_code == 200
        assert (await client.get("/api/v1/runs", headers=operator_headers)).status_code == 200
        assert (await client.get("/api/v1/users", headers=operator_headers)).status_code == 403
        assert (await client.get("/api/v1/audit-events", headers=operator_headers)).status_code == 403

        # Admin can access users, audit-events, services, runs, and health
        assert (await client.get("/api/v1/users", headers=admin_headers)).status_code == 200
        assert (await client.get("/api/v1/audit-events", headers=admin_headers)).status_code == 200
        assert (await client.get("/api/v1/services", headers=admin_headers)).status_code == 200
        assert (await client.get("/api/v1/runs", headers=admin_headers)).status_code == 200
        assert (await client.get("/api/v1/health")).status_code == 200


@pytest.mark.anyio
async def test_admin_user_creation_deactivation_and_inactive_login_block(
    make_gateway_app,
    admin_headers,
    prepare_test_database,
) -> None:
    """Admin creates a user, user logs in, admin deactivates user, login and token are blocked."""
    app, doc_client = make_gateway_app()
    new_username = f"temp_op_{secrets.token_hex(4)}"
    new_password = secrets.token_urlsafe(16)

    async with doc_client, httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        create_resp = await client.post(
            "/api/v1/users",
            headers=admin_headers,
            json={
                "username": new_username,
                "email": f"{new_username}@finai.test",
                "password": new_password,
                "role": "operator",
            },
        )
        assert create_resp.status_code == 201
        created_user = create_resp.json()["data"]
        user_id = created_user["id"]
        assert "password_hash" not in create_resp.text

        # Duplicate user rejected
        dup_resp = await client.post(
            "/api/v1/users",
            headers=admin_headers,
            json={
                "username": new_username,
                "email": f"{new_username}@finai.test",
                "password": new_password,
                "role": "operator",
            },
        )
        assert dup_resp.status_code == 409
        assert dup_resp.json()["errors"][0]["code"] == "DUPLICATE_USER"

        # New user logs in and gets token
        login_resp = await client.post(
            "/api/v1/auth/login",
            json={"username": new_username, "password": new_password},
        )
        assert login_resp.status_code == 200
        user_token = login_resp.json()["data"]["access_token"]

        # Admin fetches user by ID
        get_resp = await client.get(f"/api/v1/users/{user_id}", headers=admin_headers)
        assert get_resp.status_code == 200
        assert get_resp.json()["data"]["username"] == new_username

        # Admin cannot deactivate themselves
        admin_id = prepare_test_database["admin"]["id"]
        self_deact = await client.patch(
            f"/api/v1/users/{admin_id}/status",
            headers=admin_headers,
            json={"is_active": False},
        )
        assert self_deact.status_code == 422
        assert self_deact.json()["errors"][0]["code"] == "SELF_DEACTIVATION_FORBIDDEN"

        # Admin deactivates the new user
        deact_resp = await client.patch(
            f"/api/v1/users/{user_id}/status",
            headers=admin_headers,
            json={"is_active": False},
        )
        assert deact_resp.status_code == 200
        assert deact_resp.json()["data"]["is_active"] is False

        # Existing JWT for deactivated user is rejected immediately
        blocked_me = await client.get(
            "/api/v1/auth/me",
            headers={"Authorization": f"Bearer {user_token}"},
        )
        assert blocked_me.status_code == 401
        assert blocked_me.json()["errors"][0]["code"] == "INACTIVE_USER"

        # Deactivated user cannot log in again
        blocked_login = await client.post(
            "/api/v1/auth/login",
            json={"username": new_username, "password": new_password},
        )
        assert blocked_login.status_code == 401
        assert blocked_login.json()["errors"][0]["code"] == "INACTIVE_USER"


def test_initial_admin_bootstrap_prevents_duplicates_and_skips_missing(
    test_settings: Settings,
) -> None:
    """Bootstrap skips when env credentials are missing and never duplicates an existing admin."""
    manager = DatabaseManager(test_settings)
    try:
        with manager.session_scope() as session:
            # 1) Missing INITIAL_ADMIN_* skips safely
            assert bootstrap_initial_admin(session, test_settings) is None

            # 2) Configured INITIAL_ADMIN_* still does not duplicate when an admin exists
            configured = test_settings.model_copy(
                update={
                    "initial_admin_username": "extra_admin",
                    "initial_admin_email": "extra_admin@finai.test",
                    "initial_admin_password": secrets.token_urlsafe(16),
                }
            )
            assert bootstrap_initial_admin(session, configured) is None

            # 3) Remove all admins temporarily to verify bootstrap creates & hashes properly
            existing_admins = list(
                session.scalars(select(User).where(User.role == "admin")).all()
            )
            admin_snapshots = [
                (u.id, u.username, u.email, u.password_hash, u.is_active) for u in existing_admins
            ]
            for u in existing_admins:
                session.delete(u)
            session.commit()

            created = bootstrap_initial_admin(session, configured)
            assert created is not None
            assert created.role == "admin"
            assert created.password_hash.startswith("$argon2")
            assert created.password_hash != configured.initial_admin_password

            # Clean up temporary bootstrap admin and restore original test_admin with original ID
            session.delete(created)
            session.commit()
            for uid, uname, email, pw_hash, active in admin_snapshots:
                session.add(
                    User(
                        id=uid,
                        username=uname,
                        email=email,
                        password_hash=pw_hash,
                        role="admin",
                        is_active=active,
                    )
                )
            session.commit()

            audit = session.scalar(
                select(AuditEvent).where(AuditEvent.action == "ADMIN_BOOTSTRAP")
            )
            assert audit is not None
    finally:
        manager.dispose()
