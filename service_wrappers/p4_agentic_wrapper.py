"""Starlette HTTP wrapper for Project 4: Agentic Financial Workflow."""

from __future__ import annotations

import os
import re
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

P4_DIR = Path(os.environ.get("P4_PROJECT_DIR", r"F:\fun\bajaj\P4\P4_Project"))
if str(P4_DIR) not in sys.path:
    sys.path.insert(0, str(P4_DIR))

from database.db import DEFAULT_DB_PATH, get_loan_by_case_id, seed_synthetic_loans  # noqa: E402
from workflow.graph import DEFAULT_CHECKPOINT_DB_PATH, run_workflow  # noqa: E402

from service_wrappers.common import (  # noqa: E402
    REQUEST_ID_HEADER,
    envelope_response,
    error_envelope,
    read_json_body,
    resolve_request_id,
)

SERVICE_NAME = "agentic-workflow-real"
_CASE_REF_RE = re.compile(r"^CASE-\d{3,}$", re.IGNORECASE)
_STATE: dict[str, Any] = {"db_ready": False}


@asynccontextmanager
async def lifespan(_app: Starlette):
    try:
        seed_synthetic_loans(db_path=DEFAULT_DB_PATH)
        _STATE["db_ready"] = True
    except Exception:  # noqa: BLE001
        _STATE["db_ready"] = False
    yield


async def health(request: Request) -> JSONResponse:
    """Return healthy when Project 4 SQLite database is seeded and accessible."""
    req_id = resolve_request_id(request)
    is_ready = bool(_STATE["db_ready"])
    return JSONResponse(
        status_code=200,
        content={
            "status": "healthy" if is_ready else "degraded",
            "service": SERVICE_NAME,
            "mode": "real",
            "version": "v1",
        },
        headers={REQUEST_ID_HEADER: req_id},
    )


async def create_case(request: Request) -> JSONResponse:
    """Invoke Project 4 run_workflow in deterministic mode for explicit seeded CASE-XXX records."""
    req_id = resolve_request_id(request)
    if not _STATE["db_ready"]:
        return error_envelope(
            request_id=req_id,
            service=SERVICE_NAME,
            code="SERVICE_UNAVAILABLE",
            message="Project 4 workflow database is not ready.",
            status_code=503,
            retryable=True,
        )

    try:
        body = await read_json_body(request)
    except ValueError as exc:
        return error_envelope(
            request_id=req_id,
            service=SERVICE_NAME,
            code="INVALID_REQUEST",
            message=str(exc),
            status_code=422,
        )

    raw_case_ref = str(body.get("case_reference") or "").strip()
    summary_notes = str(body.get("summary_notes") or "").strip()
    risk_category = str(body.get("risk_category") or "moderate").strip()
    require_human_review = bool(body.get("require_human_review", True))

    if not raw_case_ref or len(summary_notes) < 5:
        return error_envelope(
            request_id=req_id,
            service=SERVICE_NAME,
            code="INVALID_REQUEST",
            message="case_reference and summary_notes (at least 5 characters) are required.",
            status_code=422,
        )

    # Critical safety rule: never silently alias arbitrary case references to unrelated P4 cases
    if not _CASE_REF_RE.match(raw_case_ref):
        return error_envelope(
            request_id=req_id,
            service=SERVICE_NAME,
            code="INVALID_CASE_REFERENCE",
            message=(
                f"Case reference '{raw_case_ref}' is not a valid Project 4 seeded identifier "
                "(expected format CASE-001..CASE-028)."
            ),
            status_code=422,
        )

    normalized_case_id = raw_case_ref.upper()
    existing_loan = get_loan_by_case_id(normalized_case_id, db_path=DEFAULT_DB_PATH)
    if existing_loan is None:
        return error_envelope(
            request_id=req_id,
            service=SERVICE_NAME,
            code="UNKNOWN_CASE_REFERENCE",
            message=f"Seeded synthetic case '{normalized_case_id}' was not found in Project 4.",
            status_code=422,
        )

    # Default to deterministic mode (enable_llm=False) unless explicitly enabled via env
    enable_llm = os.environ.get("P4_ENABLE_LLM", "false").strip().lower() == "true"
    p4_state = run_workflow(
        case_id=normalized_case_id,
        enquiry_text=summary_notes,
        db_path=DEFAULT_DB_PATH,
        enable_llm=enable_llm,
        enable_approval=False,
        checkpoint_db_path=DEFAULT_CHECKPOINT_DB_PATH,
    )

    if p4_state.workflow_status.startswith("FAILED"):
        return error_envelope(
            request_id=req_id,
            service=SERVICE_NAME,
            code="WORKFLOW_FAILED",
            message=p4_state.error_message or "Project 4 workflow execution failed.",
            status_code=502,
        )

    human_review_required = require_human_review or risk_category in {"elevated", "high"}
    execution_status = "REVIEW_PENDING" if human_review_required else "COMPLETED"
    checkpoint_reason = (
        f"Project 4 deterministic retrieval completed ({p4_state.workflow_run_id}); "
        f"paused for Project 5 human-review checkpoint (risk_category={risk_category})."
        if human_review_required
        else f"Project 4 deterministic workflow completed ({p4_state.workflow_run_id})."
    )

    return envelope_response(
        request_id=req_id,
        service=SERVICE_NAME,
        status="success",
        data={
            "workflow_case_id": p4_state.workflow_run_id,
            "case_reference": normalized_case_id,
            "execution_status": execution_status,
            "human_review_required": human_review_required,
            "checkpoint_reason": checkpoint_reason,
            "steps_executed": p4_state.executed_nodes or ["validate_input", "retrieve_loan"],
            "warnings": [
                "REAL_PROJECT_4_DETERMINISTIC_MODE"
                if not enable_llm
                else "REAL_PROJECT_4_LLM_MODE"
            ],
            "synthetic_data": True,
            "service_mode": "real",
        },
        errors=[],
        metadata={
            "mode": "real",
            "synthetic": True,
            "bounded": True,
            "p4_workflow_status": p4_state.workflow_status,
            "p4_enable_llm": enable_llm,
        },
        status_code=200,
    )


app = Starlette(
    lifespan=lifespan,
    routes=[
        Route("/health", health, methods=["GET"]),
        Route("/api/v1/cases", create_case, methods=["POST"]),
    ],
)
