"""Dedicated HTTPX client communicating exclusively with Project 5 FastAPI."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any
from uuid import uuid4

import httpx

from ui.config import UISettings, get_ui_settings


@dataclass(frozen=True)
class APIResult:
    """Normalized response object from Project 5 FastAPI endpoints."""

    ok: bool
    status_code: int
    request_id: str
    service: str
    data: Any = None
    errors: list[dict[str, Any]] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)
    error_code: str | None = None
    error_message: str | None = None
    unauthorized: bool = False


def _normalize_response(resp: httpx.Response, fallback_request_id: str) -> APIResult:
    header_req_id = resp.headers.get("X-Request-ID") or fallback_request_id
    try:
        body = resp.json()
    except ValueError:
        return APIResult(
            ok=False,
            status_code=resp.status_code,
            request_id=header_req_id,
            service="platform-gateway",
            error_code="INVALID_API_RESPONSE",
            error_message=f"Backend returned non-JSON response (HTTP {resp.status_code}).",
            unauthorized=resp.status_code == 401,
        )

    if not isinstance(body, dict):
        return APIResult(
            ok=False,
            status_code=resp.status_code,
            request_id=header_req_id,
            service="platform-gateway",
            error_code="INVALID_API_RESPONSE",
            error_message="Backend response payload was not a valid JSON object.",
            unauthorized=resp.status_code == 401,
        )

    req_id = str(body.get("request_id") or header_req_id)
    service = str(body.get("service") or "platform-gateway")
    status_str = str(body.get("status") or "")
    errors = body.get("errors") if isinstance(body.get("errors"), list) else []
    metadata = body.get("metadata") if isinstance(body.get("metadata"), dict) else {}
    data = body.get("data")

    is_ok = 200 <= resp.status_code < 300 and status_str == "success"
    first_err = errors[0] if errors and isinstance(errors[0], dict) else {}
    err_code = first_err.get("code")
    err_msg = first_err.get("message")
    if not is_ok and not err_msg:
        err_msg = f"Request failed with HTTP {resp.status_code}."
        err_code = err_code or f"HTTP_{resp.status_code}"

    return APIResult(
        ok=is_ok,
        status_code=resp.status_code,
        request_id=req_id,
        service=service,
        data=data,
        errors=errors,
        metadata=metadata,
        error_code=str(err_code) if err_code is not None else None,
        error_message=str(err_msg) if err_msg is not None else None,
        unauthorized=resp.status_code == 401,
    )


class FinAIPlatformClient:
    """Thin synchronous HTTPX wrapper for the Streamlit UI layer."""

    def __init__(
        self,
        settings: UISettings | None = None,
        *,
        transport: httpx.BaseTransport | None = None,
        http_client: httpx.Client | None = None,
    ) -> None:
        self.settings = settings or get_ui_settings()
        self._transport = transport
        self._injected_client = http_client

    def _build_client(self) -> tuple[httpx.Client, bool]:
        if self._injected_client is not None:
            return self._injected_client, False
        client = httpx.Client(
            base_url=self.settings.api_base_url,
            timeout=httpx.Timeout(self.settings.request_timeout_seconds, connect=5.0),
            transport=self._transport,
        )
        return client, True

    def _request(
        self,
        method: str,
        path: str,
        *,
        token: str | None = None,
        json_body: dict[str, Any] | None = None,
        params: dict[str, Any] | None = None,
        data: dict[str, Any] | None = None,
        files: dict[str, Any] | None = None,
    ) -> APIResult:
        req_id = f"ui_{uuid4().hex[:14]}"
        headers: dict[str, str] = {"X-Request-ID": req_id}
        if token:
            headers["Authorization"] = f"Bearer {token}"

        client, should_close = self._build_client()
        try:
            resp = client.request(
                method,
                path,
                headers=headers,
                json=json_body,
                params=params,
                data=data,
                files=files,
            )
            return _normalize_response(resp, req_id)
        except httpx.TimeoutException:
            return APIResult(
                ok=False,
                status_code=504,
                request_id=req_id,
                service="platform-gateway",
                error_code="UI_API_TIMEOUT",
                error_message=(
                    f"Request to Project 5 backend timed out after "
                    f"{self.settings.request_timeout_seconds:.0f}s."
                ),
            )
        except httpx.RequestError:
            return APIResult(
                ok=False,
                status_code=503,
                request_id=req_id,
                service="platform-gateway",
                error_code="UI_API_UNAVAILABLE",
                error_message=(
                    f"Could not connect to Project 5 backend at {self.settings.api_base_url}."
                ),
            )
        finally:
            if should_close:
                client.close()

    # Authentication
    def login(self, username: str, password: str) -> APIResult:
        return self._request(
            "POST",
            "/api/v1/auth/login",
            json_body={"username": username, "password": password},
        )

    def get_me(self, token: str) -> APIResult:
        return self._request("GET", "/api/v1/auth/me", token=token)

    # Health, Service Registry, and Lifecycle
    def get_health(self, token: str | None = None) -> APIResult:
        return self._request("GET", "/api/v1/health", token=token)

    def list_services(self, token: str) -> APIResult:
        return self._request("GET", "/api/v1/services", token=token)

    def set_service_mode(self, token: str, service_name: str, mode: str) -> APIResult:
        return self._request(
            "PATCH",
            f"/api/v1/services/{service_name}/mode",
            token=token,
            json_body={"mode": mode},
        )

    def list_lifecycle_services(self, token: str) -> APIResult:
        return self._request("GET", "/api/v1/lifecycle/services", token=token)

    def start_service(self, token: str, service_name: str) -> APIResult:
        return self._request(
            "POST",
            f"/api/v1/lifecycle/services/{service_name}/start",
            token=token,
        )

    def stop_service(self, token: str, service_name: str) -> APIResult:
        return self._request(
            "POST",
            f"/api/v1/lifecycle/services/{service_name}/stop",
            token=token,
        )

    # Individual AI Capabilities
    def extract_document(self, token: str, payload: dict[str, Any]) -> APIResult:
        return self._request(
            "POST",
            "/api/v1/documents/extract",
            token=token,
            json_body=payload,
        )

    def upload_document(
        self,
        token: str,
        *,
        filename: str,
        raw_bytes: bytes,
        content_type: str,
        document_type: str,
        document_id: str | None = None,
    ) -> APIResult:
        form_data: dict[str, str] = {"document_type": document_type}
        if document_id and document_id.strip():
            form_data["document_id"] = document_id.strip()
        return self._request(
            "POST",
            "/api/v1/documents/upload",
            token=token,
            data=form_data,
            files={"file": (filename, raw_bytes, content_type)},
        )

    def evaluate_risk(self, token: str, payload: dict[str, Any]) -> APIResult:
        return self._request(
            "POST",
            "/api/v1/risk/evaluate",
            token=token,
            json_body=payload,
        )

    def assist_voice(self, token: str, payload: dict[str, Any]) -> APIResult:
        return self._request(
            "POST",
            "/api/v1/voice/assist",
            token=token,
            json_body=payload,
        )

    def create_agentic_case(self, token: str, payload: dict[str, Any]) -> APIResult:
        return self._request(
            "POST",
            "/api/v1/workflows/cases",
            token=token,
            json_body=payload,
        )

    # Orchestrator & Human Review
    def launch_workflow(self, token: str, payload: dict[str, Any]) -> APIResult:
        return self._request(
            "POST",
            "/api/v1/orchestrator/workflows",
            token=token,
            json_body=payload,
        )

    def list_workflows(
        self,
        token: str,
        *,
        limit: int = 50,
        offset: int = 0,
    ) -> APIResult:
        return self._request(
            "GET",
            "/api/v1/orchestrator/workflows",
            token=token,
            params={"limit": limit, "offset": offset},
        )

    def get_workflow(self, token: str, run_id: str) -> APIResult:
        return self._request(
            "GET",
            f"/api/v1/orchestrator/workflows/{run_id}",
            token=token,
        )

    def review_workflow(
        self,
        token: str,
        run_id: str,
        *,
        decision: str,
        notes: str | None = None,
    ) -> APIResult:
        body: dict[str, Any] = {"decision": decision}
        if notes and notes.strip():
            body["notes"] = notes.strip()
        return self._request(
            "POST",
            f"/api/v1/orchestrator/workflows/{run_id}/review",
            token=token,
            json_body=body,
        )

    def cancel_workflow(self, token: str, run_id: str) -> APIResult:
        return self._request(
            "POST",
            f"/api/v1/orchestrator/workflows/{run_id}/cancel",
            token=token,
        )
