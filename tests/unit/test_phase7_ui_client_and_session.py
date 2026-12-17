"""Unit tests for Phase 7 HTTPX UI client, session/RBAC helpers, and assistant router."""

import httpx
import pytest

from ui.assistant_router import dispatch_assistant_operation
from ui.client import FinAIPlatformClient
from ui.config import UISettings
from ui.session import (
    ALL_PAGES,
    clear_session_state,
    handle_api_result_auth,
    init_session_state,
    is_token_expired,
    set_authenticated_session,
    visible_pages_for_role,
)
from ui.views.documents import build_document_payload


def test_role_based_navigation_visibility() -> None:
    admin_pages = visible_pages_for_role("admin")
    operator_pages = visible_pages_for_role("operator")
    viewer_pages = visible_pages_for_role("viewer")

    assert admin_pages == list(ALL_PAGES)
    assert operator_pages == list(ALL_PAGES)
    assert viewer_pages == [
        "Dashboard",
        "Workflow Management",
        "Human Review",
        "Service Monitoring",
    ]
    assert "AI Assistant" not in viewer_pages
    assert "Document Intelligence" not in viewer_pages


def test_session_auth_expiration_and_logout_clearing() -> None:
    state: dict = {}
    init_session_state(state)
    assert is_token_expired(state, now_ts=1000.0) is True

    set_authenticated_session(
        state,
        token="tok_ephemeral_test",
        expires_in_seconds=60,
        user_info={"username": "op_user", "role": "operator"},
        now_ts=1000.0,
    )
    assert is_token_expired(state, now_ts=1030.0) is False
    assert is_token_expired(state, now_ts=1061.0) is True

    clear_session_state(state, notice="Logged out")
    assert state["auth_token"] is None
    assert state["user_info"] is None
    assert state["auth_notice"] == "Logged out"


def test_api_client_auth_header_and_401_clearing() -> None:
    captured_auth: list[str | None] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured_auth.append(request.headers.get("Authorization"))
        return httpx.Response(
            status_code=401,
            json={
                "request_id": "req_401",
                "service": "platform-auth",
                "api_version": "v1",
                "status": "error",
                "data": None,
                "errors": [{"code": "TOKEN_EXPIRED", "message": "Token expired"}],
                "metadata": {},
            },
        )

    client = FinAIPlatformClient(UISettings(), transport=httpx.MockTransport(handler))
    res = client.get_me("jwt_test_value")
    assert captured_auth == ["Bearer jwt_test_value"]
    assert res.ok is False
    assert res.unauthorized is True
    assert res.error_code == "TOKEN_EXPIRED"

    state: dict = {}
    init_session_state(state)
    set_authenticated_session(
        state,
        token="jwt_test_value",
        expires_in_seconds=120,
        user_info={"username": "u", "role": "viewer"},
    )
    cleared = handle_api_result_auth(state, res)
    assert cleared is True
    assert state["auth_token"] is None


def test_api_client_handles_connection_failure_timeout_and_invalid_responses() -> None:
    def connect_fail(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    c_down = FinAIPlatformClient(UISettings(), transport=httpx.MockTransport(connect_fail))
    down_res = c_down.get_health()
    assert down_res.ok is False
    assert down_res.status_code == 503
    assert down_res.error_code == "UI_API_UNAVAILABLE"

    def timeout_fail(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out", request=request)

    c_to = FinAIPlatformClient(UISettings(), transport=httpx.MockTransport(timeout_fail))
    to_res = c_to.evaluate_risk("tok", {"case_id": "syn_1"})
    assert to_res.ok is False
    assert to_res.status_code == 504
    assert to_res.error_code == "UI_API_TIMEOUT"

    def bad_json(request: httpx.Request) -> httpx.Response:
        return httpx.Response(status_code=502, text="Bad Gateway HTML")

    c_bad = FinAIPlatformClient(UISettings(), transport=httpx.MockTransport(bad_json))
    bad_res = c_bad.list_services("tok")
    assert bad_res.ok is False
    assert bad_res.error_code == "INVALID_API_RESPONSE"


def test_document_payload_builder_supports_pdf_images_text_and_rejects_oversize() -> None:
    pdf_payload, err = build_document_payload(
        filename="synthetic.pdf",
        raw_bytes=b"%PDF-1.4\n%synthetic",
        document_type="synthetic_payslip",
        document_id="syn_pdf_1",
    )
    assert err is None and pdf_payload is not None
    assert pdf_payload["content_type"] == "application/pdf"
    assert str(pdf_payload["content"]).startswith("base64:")

    png_payload, png_err = build_document_payload(
        filename="synthetic.png",
        raw_bytes=b"\x89PNG\r\n\x1a\nfake",
        document_type="synthetic_id",
        document_id="syn_png_1",
    )
    assert png_err is None and png_payload is not None
    assert png_payload["content_type"] == "image/png"
    assert str(png_payload["content"]).startswith("base64:")

    bad_ext, ext_err = build_document_payload(
        filename="bad.exe",
        raw_bytes=b"MZ",
        document_type="synthetic_id",
        document_id="syn_bad",
    )
    assert bad_ext is None and ext_err is not None

    huge, huge_err = build_document_payload(
        filename="huge.pdf",
        raw_bytes=b"A" * 45_000,
        document_type="synthetic_statement",
        document_id="syn_huge",
    )
    assert huge is None and "50,000-character" in (huge_err or "")


def test_assistant_deterministic_routing_and_unknown_operation() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v1/voice/assist":
            return httpx.Response(
                200,
                json={
                    "request_id": "req_ast_1",
                    "service": "voice-ai",
                    "api_version": "v1",
                    "status": "success",
                    "data": {
                        "session_id": "syn_s1",
                        "language": "hi",
                        "channel": "text",
                        "response_text": "Synthetic Hindi FAQ answer",
                        "intent_detected": "emi_faq",
                        "warnings": [],
                        "synthetic_data": True,
                        "service_mode": "mock",
                    },
                    "errors": [],
                    "metadata": {},
                },
            )
        raise AssertionError(f"Unexpected path {request.url.path}")

    client = FinAIPlatformClient(UISettings(), transport=httpx.MockTransport(handler))
    ok_rec = dispatch_assistant_operation(
        client,
        token="tok",
        operation="voice_assistance",
        user_request="EMI kya hai?",
        params={"language": "hi"},
    )
    assert ok_rec.status == "success"
    assert ok_rec.request_id == "req_ast_1"

    bad_op = dispatch_assistant_operation(
        client,
        token="tok",
        operation="unrestricted_transfer",
        user_request="Send money",
        params={},
    )
    assert bad_op.status == "rejected"
    assert bad_op.error_code == "UNSUPPORTED_OPERATION"

    blank_rec = dispatch_assistant_operation(
        client,
        token="tok",
        operation="voice_assistance",
        user_request="   ",
        params={},
    )
    assert blank_rec.status == "rejected"
    assert blank_rec.error_code == "EMPTY_REQUEST"
