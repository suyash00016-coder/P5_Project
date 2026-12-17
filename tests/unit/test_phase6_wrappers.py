"""Phase 6B wrapper verification tests invoked inside Projects 1-4 virtualenvs."""

import json
import os
import subprocess
from pathlib import Path

import pytest

from app.schemas.common import APIResponse
from app.schemas.document import DownstreamDocumentExtractResponse, DownstreamHealthResponse
from app.schemas.risk import RiskEvaluateData
from app.schemas.voice import VoiceAssistData
from app.schemas.workflow import WorkflowCaseData
from app.services.lifecycle import ALLOWLISTED_SERVICES, load_lifecycle_catalog

_PROJECT_ROOT = Path(__file__).resolve().parents[2]
_CATALOG = load_lifecycle_catalog(_PROJECT_ROOT / "config" / "services_lifecycle.json")

_ASGI_RUNNER = r"""
import asyncio, importlib, json, sys

async def call_app(app, method, path, payload=None, req_id="req_wrapper_test"):
    body = json.dumps(payload).encode("utf-8") if payload is not None else b""
    headers = [(b"x-request-id", req_id.encode("ascii"))]
    if payload is not None:
        headers.append((b"content-type", b"application/json"))
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": method,
        "path": path,
        "raw_path": path.encode("ascii"),
        "query_string": b"",
        "headers": headers,
        "client": ("127.0.0.1", 0),
        "server": ("127.0.0.1", 8000),
    }
    sent = False
    async def receive():
        nonlocal sent
        if not sent:
            sent = True
            return {"type": "http.request", "body": body, "more_body": False}
        return {"type": "http.disconnect"}
    status_code = 500
    resp_headers = {}
    chunks = []
    async def send(msg):
        nonlocal status_code, resp_headers
        if msg["type"] == "http.response.start":
            status_code = msg["status"]
            resp_headers = {
                k.decode("latin1").lower(): v.decode("latin1")
                for k, v in msg.get("headers", [])
            }
        elif msg["type"] == "http.response.body":
            chunks.append(msg.get("body", b""))
    await app(scope, receive, send)
    raw = b"".join(chunks).decode("utf-8")
    return {
        "status": status_code,
        "headers": resp_headers,
        "json": json.loads(raw) if raw else None,
    }

async def main():
    mod_name, attr_name = sys.argv[1].split(":", 1)
    cases = json.loads(sys.argv[2])
    mod = importlib.import_module(mod_name)
    app = getattr(mod, attr_name)
    results = []
    async with app.router.lifespan_context(app):
        for case in cases:
            results.append(
                await call_app(
                    app,
                    case["method"],
                    case["path"],
                    case.get("payload"),
                    case.get("request_id", "req_wrapper_test"),
                )
            )
    print(json.dumps(results))

asyncio.run(main())
"""


def _run_in_service_venv(service_name: str, cases: list[dict[str, object]]) -> list[dict[str, object]]:
    spec = _CATALOG[service_name]
    env = os.environ.copy()
    env.update(spec.env)
    proc = subprocess.run(
        [spec.python_executable, "-c", _ASGI_RUNNER, spec.module, json.dumps(cases)],
        cwd=spec.working_directory,
        env=env,
        capture_output=True,
        text=True,
        timeout=90,
        check=False,
    )
    assert proc.returncode == 0, (
        f"Subprocess failed for {service_name} (rc={proc.returncode}): {proc.stderr[-600:]}"
    )
    return json.loads(proc.stdout)


def test_catalog_contains_all_four_allowlisted_services() -> None:
    assert set(_CATALOG.keys()) == set(ALLOWLISTED_SERVICES)
    assert _CATALOG["document-intelligence"].port == 8011
    assert _CATALOG["risk-ai"].port == 8012
    assert _CATALOG["voice-ai"].port == 8013
    assert _CATALOG["agentic-workflow"].port == 8014


def test_p1_wrapper_executes_in_p1_venv_and_matches_contract() -> None:
    cases = [
        {"method": "GET", "path": "/health", "request_id": "req_p1_health"},
        {
            "method": "POST",
            "path": "/api/v1/extract",
            "request_id": "req_p1_extract",
            "payload": {
                "document_id": "syn_p1_001",
                "document_type": "payslip",
                "filename": "synthetic_payslip.txt",
                "content_type": "text/plain",
                "content": (
                    "PAYSLIP\n"
                    "Employer: Synthetic Corp\n"
                    "Employee Name: Synthetic Applicant Alpha\n"
                    "Pay Period: 2026-03\n"
                    "Basic Salary: 4000.00\n"
                    "Allowance: 1000.00\n"
                    "Gross Pay: 5000.00\n"
                    "Deductions: 500.00\n"
                    "Net Pay: 4500.00\n"
                ),
                "metadata": {"source": "pytest"},
            },
        },
    ]
    results = _run_in_service_venv("document-intelligence", cases)
    health_res, extract_res = results

    assert health_res["status"] == 200
    assert health_res["headers"]["x-request-id"] == "req_p1_health"
    health = DownstreamHealthResponse.model_validate(health_res["json"])
    assert health.mode == "real"
    assert health.status == "healthy"

    assert extract_res["status"] == 200
    assert extract_res["headers"]["x-request-id"] == "req_p1_extract"
    extracted = DownstreamDocumentExtractResponse.model_validate(extract_res["json"])
    assert extracted.mode == "real"
    assert extracted.synthetic is True
    assert extracted.extracted_fields["p1_classified_type"] == "payslip"
    assert extracted.extracted_fields["net_pay"] == pytest.approx(4500.0)


def test_p2_wrapper_executes_in_p2_venv_and_validates_inputs() -> None:
    cases = [
        {"method": "GET", "path": "/health", "request_id": "req_p2_health"},
        {
            "method": "POST",
            "path": "/api/v1/evaluate",
            "request_id": "req_p2_eval",
            "payload": {
                "case_id": "syn_case_p2_001",
                "applicant_alias": "Synthetic Applicant Alpha",
                "monthly_synthetic_income": 6000.0,
                "monthly_synthetic_obligations": 1200.0,
                "synthetic_credit_utilization": 0.2,
                "synthetic_history_months": 36,
                "requested_synthetic_amount": 12000.0,
                "currency": "SYN",
                "metadata": {"source": "pytest"},
            },
        },
        {
            "method": "POST",
            "path": "/api/v1/evaluate",
            "request_id": "req_p2_bad_currency",
            "payload": {
                "case_id": "syn_case_p2_002",
                "applicant_alias": "Synthetic Applicant Alpha",
                "monthly_synthetic_income": 5000.0,
                "monthly_synthetic_obligations": 1000.0,
                "synthetic_credit_utilization": 0.2,
                "synthetic_history_months": 24,
                "requested_synthetic_amount": 10000.0,
                "currency": "USD",
            },
        },
        {
            "method": "POST",
            "path": "/api/v1/evaluate",
            "request_id": "req_p2_missing",
            "payload": {"case_id": "syn_case_p2_003"},
        },
    ]
    results = _run_in_service_venv("risk-ai", cases)
    health_res, ok_res, bad_curr_res, missing_res = results

    assert health_res["status"] == 200
    health = DownstreamHealthResponse.model_validate(health_res["json"])
    assert health.mode == "real"
    assert health.status == "healthy"

    assert ok_res["status"] == 200
    assert ok_res["headers"]["x-request-id"] == "req_p2_eval"
    envelope = APIResponse[RiskEvaluateData].model_validate(ok_res["json"])
    assert envelope.status == "success"
    assert envelope.data is not None
    assert envelope.data.service_mode == "real"
    assert envelope.data.synthetic_data is True
    assert 0.0 <= envelope.data.educational_risk_score <= 100.0
    assert "synthetic feature mapping" in envelope.data.explanation.lower()

    assert bad_curr_res["status"] == 422
    assert bad_curr_res["json"]["errors"][0]["code"] == "INVALID_REQUEST"
    assert missing_res["status"] == 422
    assert missing_res["json"]["errors"][0]["code"] == "INVALID_REQUEST"


def test_p3_wrapper_executes_in_p3_venv_and_rejects_unsupported_languages() -> None:
    cases = [
        {"method": "GET", "path": "/health", "request_id": "req_p3_health"},
        {
            "method": "POST",
            "path": "/api/v1/assist",
            "request_id": "req_p3_en",
            "payload": {
                "session_id": "syn_sess_p3_001",
                "query_text": "What is a fixed deposit?",
                "language": "en",
                "channel": "text",
            },
        },
        {
            "method": "POST",
            "path": "/api/v1/assist",
            "request_id": "req_p3_hi",
            "payload": {
                "session_id": "syn_sess_p3_002",
                "query_text": "EMI kya hoti hai?",
                "language": "hi",
                "channel": "text",
            },
        },
        {
            "method": "POST",
            "path": "/api/v1/assist",
            "request_id": "req_p3_ta",
            "payload": {
                "session_id": "syn_sess_p3_003",
                "query_text": "Test Tamil request",
                "language": "ta",
                "channel": "text",
            },
        },
        {
            "method": "POST",
            "path": "/api/v1/assist",
            "request_id": "req_p3_te",
            "payload": {
                "session_id": "syn_sess_p3_004",
                "query_text": "Test Telugu request",
                "language": "te",
                "channel": "text",
            },
        },
    ]
    results = _run_in_service_venv("voice-ai", cases)
    health_res, en_res, hi_res, ta_res, te_res = results

    assert health_res["status"] == 200
    health = DownstreamHealthResponse.model_validate(health_res["json"])
    assert health.mode == "real"
    assert health.status == "healthy"

    for lang_res, expected_lang in ((en_res, "en"), (hi_res, "hi")):
        assert lang_res["status"] == 200
        envelope = APIResponse[VoiceAssistData].model_validate(lang_res["json"])
        assert envelope.data is not None
        assert envelope.data.service_mode == "real"
        assert envelope.data.language == expected_lang
        assert len(envelope.data.response_text) > 0

    for unsupported in (ta_res, te_res):
        assert unsupported["status"] == 422
        assert unsupported["json"]["status"] == "error"
        assert unsupported["json"]["errors"][0]["code"] == "UNSUPPORTED_LANGUAGE"


def test_p4_wrapper_executes_in_p4_venv_and_enforces_safe_case_mapping() -> None:
    cases = [
        {"method": "GET", "path": "/health", "request_id": "req_p4_health"},
        {
            "method": "POST",
            "path": "/api/v1/cases",
            "request_id": "req_p4_valid",
            "payload": {
                "case_reference": "CASE-001",
                "applicant_alias": "Synthetic Applicant Alpha",
                "document_id": "syn_doc_p4_001",
                "educational_risk_score": 25.0,
                "risk_category": "low",
                "summary_notes": "Synthetic loan status check for seeded case CASE-001.",
                "require_human_review": True,
            },
        },
        {
            "method": "POST",
            "path": "/api/v1/cases",
            "request_id": "req_p4_invalid_fmt",
            "payload": {
                "case_reference": "syn_case_001",
                "applicant_alias": "Synthetic Applicant Alpha",
                "document_id": "syn_doc_p4_002",
                "educational_risk_score": 25.0,
                "risk_category": "low",
                "summary_notes": "Unmapped synthetic reference should be rejected cleanly.",
                "require_human_review": True,
            },
        },
        {
            "method": "POST",
            "path": "/api/v1/cases",
            "request_id": "req_p4_unknown",
            "payload": {
                "case_reference": "CASE-999",
                "applicant_alias": "Synthetic Applicant Alpha",
                "document_id": "syn_doc_p4_003",
                "educational_risk_score": 25.0,
                "risk_category": "low",
                "summary_notes": "Missing seeded identifier should fail explicitly.",
                "require_human_review": True,
            },
        },
    ]
    results = _run_in_service_venv("agentic-workflow", cases)
    health_res, ok_res, invalid_res, unknown_res = results

    assert health_res["status"] == 200
    health = DownstreamHealthResponse.model_validate(health_res["json"])
    assert health.mode == "real"
    assert health.status == "healthy"

    assert ok_res["status"] == 200
    assert ok_res["headers"]["x-request-id"] == "req_p4_valid"
    envelope = APIResponse[WorkflowCaseData].model_validate(ok_res["json"])
    assert envelope.data is not None
    assert envelope.data.service_mode == "real"
    assert envelope.data.case_reference == "CASE-001"
    assert envelope.data.execution_status == "REVIEW_PENDING"
    assert envelope.data.human_review_required is True

    assert invalid_res["status"] == 422
    assert invalid_res["json"]["errors"][0]["code"] == "INVALID_CASE_REFERENCE"

    assert unknown_res["status"] == 422
    assert unknown_res["json"]["errors"][0]["code"] == "UNKNOWN_CASE_REFERENCE"
