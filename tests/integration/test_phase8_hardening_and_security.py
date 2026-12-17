"""Phase 8 integration tests for document upload hardening, security/RBAC, and failure handling."""

import glob
import os
import tempfile
from datetime import timedelta

import httpx
import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.core.security import create_access_token
from app.db.init_db import init_database
from app.main import create_app
from app.services.registry import update_service_config
from app.services.user_service import update_user_status
from ui.client import FinAIPlatformClient
from ui.config import UISettings


def _count_finai_temp_files() -> int:
    return len(glob.glob(os.path.join(tempfile.gettempdir(), "finai_upload_*")))


@pytest.mark.anyio
async def test_multipart_upload_supports_large_valid_pdf_images_text_and_cleans_temp_files(
    make_gateway_app,
    operator_headers,
    caplog,
) -> None:
    app, doc_client = make_gateway_app()
    before_tmp = _count_finai_temp_files()

    # >120 KB valid %PDF- payload (previously impossible under 50,000-char JSON limit)
    large_pdf = b"%PDF-1.4\n" + (b"% synthetic pdf payload line\n" * 4500)
    assert len(large_pdf) > 120_000

    valid_png = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDRsynthetic_png_body"
    valid_jpg = b"\xff\xd8\xff\xe0\x00\x10JFIFsynthetic_jpeg_body"
    secret_marker = "SECRET_DOC_CONTENT_DO_NOT_LOG_987654"
    valid_txt = f"applicant: Synthetic Applicant\nnote: {secret_marker}".encode("utf-8")
    valid_json = b'{"synthetic": true, "doc_kind": "statement"}'

    async with doc_client, httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        for fname, raw, mime, doc_type in (
            ("large_synthetic.pdf", large_pdf, "application/pdf", "synthetic_statement"),
            ("sample.png", valid_png, "image/png", "synthetic_id"),
            ("sample.jpg", valid_jpg, "image/jpeg", "synthetic_id"),
            ("sample.txt", valid_txt, "text/plain", "synthetic_payslip"),
            ("sample.json", valid_json, "application/json", "synthetic_statement"),
        ):
            resp = await client.post(
                "/api/v1/documents/upload",
                headers=operator_headers,
                data={"document_type": doc_type, "document_id": f"doc_{fname}"},
                files={"file": (fname, raw, mime)},
            )
            assert resp.status_code == 200, f"{fname} failed: {resp.text}"
            body = resp.json()
            assert body["status"] == "success"
            assert body["data"]["document_id"] == f"doc_{fname}"
            assert body["metadata"]["upload_bytes"] == len(raw)

    assert _count_finai_temp_files() == before_tmp
    assert secret_marker not in caplog.text


@pytest.mark.anyio
async def test_multipart_upload_rejects_empty_spoofed_traversal_and_oversized_files(
    test_settings: Settings,
    operator_headers,
    viewer_headers,
) -> None:
    bounded_settings = test_settings.model_copy(update={"document_upload_max_bytes": 2048})
    app = create_app(custom_settings=bounded_settings)
    init_database(app.state.db_manager, bounded_settings)
    before_tmp = _count_finai_temp_files()

    from app.adapters.document_ai import DocumentAIAdapter
    from app.api.v1.deps import get_document_ai_adapter
    from mock_services.document_ai_mock import app as mock_doc_app

    mock_client = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=mock_doc_app),
        base_url=bounded_settings.document_ai_base_url,
    )
    app.dependency_overrides[get_document_ai_adapter] = lambda: DocumentAIAdapter(
        settings=bounded_settings, http_client=mock_client
    )

    try:
        async with mock_client, httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        ) as client:
            # RBAC: Viewer cannot upload documents (403)
            viewer_resp = await client.post(
                "/api/v1/documents/upload",
                headers=viewer_headers,
                data={"document_type": "synthetic_payslip"},
                files={"file": ("v.txt", b"synthetic text", "text/plain")},
            )
            assert viewer_resp.status_code == 403

            # Empty 0-byte upload -> 422 EMPTY_UPLOAD
            empty_resp = await client.post(
                "/api/v1/documents/upload",
                headers=operator_headers,
                data={"document_type": "synthetic_payslip"},
                files={"file": ("empty.txt", b"", "text/plain")},
            )
            assert empty_resp.status_code == 422
            assert empty_resp.json()["errors"][0]["code"] == "EMPTY_UPLOAD"

            # Spoofed PDF without %PDF- magic header -> 422 INVALID_DOCUMENT_CONTENT
            fake_pdf = await client.post(
                "/api/v1/documents/upload",
                headers=operator_headers,
                data={"document_type": "synthetic_statement"},
                files={"file": ("spoofed.pdf", b"not actually a pdf file", "application/pdf")},
            )
            assert fake_pdf.status_code == 422
            assert fake_pdf.json()["errors"][0]["code"] == "INVALID_DOCUMENT_CONTENT"

            # Spoofed PNG with PE MZ bytes -> 422 INVALID_DOCUMENT_CONTENT
            fake_png = await client.post(
                "/api/v1/documents/upload",
                headers=operator_headers,
                data={"document_type": "synthetic_id"},
                files={"file": ("spoofed.png", b"MZ\x90\x00not_a_png", "image/png")},
            )
            assert fake_png.status_code == 422
            assert fake_png.json()["errors"][0]["code"] == "INVALID_DOCUMENT_CONTENT"

            # Unsupported extension -> 422 UNSUPPORTED_FILE_TYPE
            bad_ext = await client.post(
                "/api/v1/documents/upload",
                headers=operator_headers,
                data={"document_type": "synthetic_id"},
                files={"file": ("payload.exe", b"MZ\x90\x00", "application/octet-stream")},
            )
            assert bad_ext.status_code == 422
            assert bad_ext.json()["errors"][0]["code"] == "UNSUPPORTED_FILE_TYPE"

            # Path traversal filename -> 422 INVALID_FILENAME
            traversal = await client.post(
                "/api/v1/documents/upload",
                headers=operator_headers,
                data={"document_type": "synthetic_payslip"},
                files={"file": ("../../etc/passwd.txt", b"synthetic text", "text/plain")},
            )
            assert traversal.status_code == 422
            assert traversal.json()["errors"][0]["code"] == "INVALID_FILENAME"

            # Oversized (> 2048 bytes configured limit) -> 413 UPLOAD_TOO_LARGE
            oversized = await client.post(
                "/api/v1/documents/upload",
                headers=operator_headers,
                data={"document_type": "synthetic_statement"},
                files={"file": ("big.pdf", b"%PDF-1.4\n" + (b"x" * 3000), "application/pdf")},
            )
            assert oversized.status_code == 413
            assert oversized.json()["errors"][0]["code"] == "UPLOAD_TOO_LARGE"
    finally:
        assert _count_finai_temp_files() == before_tmp
        app.state.db_manager.dispose()


def test_ui_client_multipart_upload_uses_upload_endpoint(make_gateway_app, prepare_test_database) -> None:
    app, _ = make_gateway_app()
    op_id = int(prepare_test_database["operator"]["id"])
    op_user = str(prepare_test_database["operator"]["username"])
    with TestClient(app) as tc:
        # Mint token using the app's own configured JWT key cleanly
        from app.core.config import get_settings

        app_settings = app.dependency_overrides[get_settings]()
        valid_tok, _ = create_access_token(
            user_id=op_id,
            username=op_user,
            role="operator",
            settings=app_settings,
        )
        ui_client = FinAIPlatformClient(UISettings(), http_client=tc)
        res = ui_client.upload_document(
            valid_tok,
            filename="ui_upload.pdf",
            raw_bytes=b"%PDF-1.4\n% synthetic ui multipart",
            content_type="application/pdf",
            document_type="synthetic_payslip",
            document_id="syn_ui_up_1",
        )
        assert res.ok is True
        assert res.data["document_id"] == "syn_ui_up_1"


@pytest.mark.anyio
async def test_security_rbac_inactive_user_and_error_redaction(
    make_gateway_app,
    test_settings: Settings,
    prepare_test_database,
    admin_headers,
    operator_headers,
    viewer_headers,
) -> None:
    app, doc_client = make_gateway_app()

    # Deactivate an ephemeral viewer token cleanly and ensure access is rejected (401)
    from app.services.user_service import create_user
    import secrets

    uname = f"temp_deact_{secrets.token_hex(4)}"
    upass = secrets.token_urlsafe(12)
    with app.state.db_manager.session_scope() as session:
        user = create_user(
            session,
            username=uname,
            email=f"{uname}@synthetic.local",
            password=upass,
            role="operator",
            request_id="req_p8_sec_create",
        )
        user_id = user.id

    tok, _ = create_access_token(
        user_id=user_id,
        username=uname,
        role="operator",
        settings=test_settings,
    )
    expired_tok, _ = create_access_token(
        user_id=user_id,
        username=uname,
        role="operator",
        settings=test_settings,
        expires_delta=timedelta(seconds=-5),
    )

    with app.state.db_manager.session_scope() as session:
        update_user_status(session, user_id=user_id, is_active=False, actor_id=1, request_id="req_p8_deact")

    async with doc_client, httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        # Invalid, expired, and deactivated tokens -> 401
        assert (await client.get("/api/v1/auth/me", headers={"Authorization": "Bearer invalid.jwt"})).status_code == 401
        assert (await client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {expired_tok}"})).status_code == 401
        assert (await client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {tok}"})).status_code == 401
        assert (await client.post("/api/v1/auth/login", json={"username": uname, "password": upass})).status_code == 401

        # RBAC separation across Admin-only, Operator-eligible, and Viewer-readonly routes
        assert (await client.get("/api/v1/audit-events", headers=operator_headers)).status_code == 403
        assert (await client.get("/api/v1/audit-events", headers=viewer_headers)).status_code == 403
        assert (await client.get("/api/v1/audit-events", headers=admin_headers)).status_code == 200
        assert (await client.get("/api/v1/users", headers=operator_headers)).status_code == 403
        assert (await client.get("/api/v1/users", headers=admin_headers)).status_code == 200
        assert (await client.post("/api/v1/workflows/cases", headers=viewer_headers, json={"case_reference": "CASE-001", "summary_notes": "viewer blocked"})).status_code == 403

        # Error envelopes must never leak database URLs or secrets
        bad_login = await client.post("/api/v1/auth/login", json={"username": uname, "password": "wrong"})
        assert "postgresql" not in bad_login.text.lower()
        assert "traceback" not in bad_login.text.lower()
