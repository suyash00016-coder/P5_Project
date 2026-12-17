"""Starlette HTTP wrapper for Project 1: Financial Document Intelligence (FDI)."""

from __future__ import annotations

import base64
import binascii
import os
import sys
from decimal import Decimal
from pathlib import Path
from typing import Any

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

P1_DIR = Path(os.environ.get("P1_PROJECT_DIR", r"F:\fun\bajaj\P1\P1_Project"))
if str(P1_DIR) not in sys.path:
    sys.path.insert(0, str(P1_DIR))

from app.extraction import (  # noqa: E402
    classify_document,
    extract_bank_statement,
    extract_document_text,
    extract_payslip,
)
from app.validation import validate_bank_statement, validate_payslip  # noqa: E402

from service_wrappers.common import (  # noqa: E402
    REQUEST_ID_HEADER,
    read_json_body,
    resolve_request_id,
)

SERVICE_NAME = "document-intelligence-real"


def _to_json_scalar(val: Any) -> Any:
    if isinstance(val, Decimal):
        return float(val)
    return val


async def health(request: Request) -> JSONResponse:
    """Return Project 1 service health."""
    req_id = resolve_request_id(request)
    return JSONResponse(
        status_code=200,
        content={
            "status": "healthy",
            "service": SERVICE_NAME,
            "mode": "real",
            "version": "v1",
        },
        headers={REQUEST_ID_HEADER: req_id},
    )


async def extract(request: Request) -> JSONResponse:
    """Invoke Project 1 real classification, extraction, and Decimal validation."""
    req_id = resolve_request_id(request)
    try:
        body = await read_json_body(request)
    except ValueError as exc:
        return JSONResponse(
            status_code=422,
            content={"detail": str(exc)},
            headers={REQUEST_ID_HEADER: req_id},
        )

    document_id = str(body.get("document_id") or "").strip()
    document_type = str(body.get("document_type") or "").strip()
    filename = str(body.get("filename") or "").strip()
    content_type = str(body.get("content_type") or "text/plain").strip()
    content = body.get("content")

    if not document_id or not document_type or not filename or not isinstance(content, str) or not content.strip():
        return JSONResponse(
            status_code=422,
            content={"detail": "Missing required extraction fields."},
            headers={REQUEST_ID_HEADER: req_id},
        )

    warnings: list[str] = []
    ocr_engine = "text_input"
    text_for_parsing = content

    # Support optional base64-encoded PDF/image content through P1's OCR/PyMuPDF pipeline
    if content.startswith("base64:"):
        encoded = content[len("base64:") :].strip()
        try:
            raw_bytes = base64.b64decode(encoded, validate=True)
        except (binascii.Error, ValueError):
            return JSONResponse(
                status_code=422,
                content={"detail": "Invalid base64 document payload."},
                headers={REQUEST_ID_HEADER: req_id},
            )
        ocr_res = extract_document_text(filename, raw_bytes)
        if ocr_res.error:
            return JSONResponse(
                status_code=422,
                content={"detail": ocr_res.error},
                headers={REQUEST_ID_HEADER: req_id},
            )
        ocr_engine = ocr_res.engine
        text_for_parsing = ocr_res.full_text

    classification = classify_document(text_for_parsing)
    extracted_fields: dict[str, Any] = {
        "p1_classified_type": classification.document_type,
        "classification_reason": classification.classification_reason,
        "extraction_engine": ocr_engine,
    }
    confidence_scores: dict[str, float] = {}

    if classification.document_type == "payslip":
        payslip_res = extract_payslip(text_for_parsing)
        val_res = validate_payslip(payslip_res)
        warnings.extend(payslip_res.warnings)
        warnings.extend(val_res.warnings)
        fields = payslip_res.fields
        for key in (
            "employer_name",
            "employee_name",
            "pay_period",
            "gross_pay",
            "deductions_total",
            "net_pay",
            "currency",
        ):
            val = getattr(fields, key)
            if val is not None:
                extracted_fields[key] = _to_json_scalar(val)
        if fields.employee_name:
            extracted_fields["employee_alias"] = fields.employee_name
        if fields.net_pay is not None:
            extracted_fields["net_synthetic_pay"] = _to_json_scalar(fields.net_pay)
        extracted_fields["validation_status"] = val_res.status
        extracted_fields["is_valid"] = val_res.is_valid
        confidence_scores["classification"] = 1.0 if classification.payslip_score >= 2 else 0.75
    elif classification.document_type == "bank_statement":
        stmt_res = extract_bank_statement(text_for_parsing)
        val_res = validate_bank_statement(stmt_res)
        warnings.extend(stmt_res.warnings)
        warnings.extend(val_res.warnings)
        meta = stmt_res.metadata
        for key in (
            "bank_name",
            "account_holder",
            "account_reference",
            "statement_period",
            "opening_balance",
            "closing_balance",
            "currency",
        ):
            val = getattr(meta, key)
            if val is not None:
                extracted_fields[key] = _to_json_scalar(val)
        if meta.account_holder:
            extracted_fields["applicant_alias"] = meta.account_holder
        total_credits = sum(
            (tx.credit for tx in stmt_res.transactions if tx.credit is not None),
            Decimal("0"),
        )
        if total_credits > Decimal("0"):
            extracted_fields["reported_monthly_inflow"] = float(total_credits)
        elif meta.closing_balance is not None:
            extracted_fields["reported_monthly_inflow"] = float(meta.closing_balance)
        extracted_fields["transaction_count"] = len(stmt_res.transactions)
        extracted_fields["validation_status"] = val_res.status
        extracted_fields["is_valid"] = val_res.is_valid
        confidence_scores["classification"] = 1.0 if classification.bank_statement_score >= 2 else 0.75
    else:
        warnings.append("P1 classifier returned 'unknown'; no synthetic fields fabricated.")
        extracted_fields["validation_status"] = "incomplete"
        extracted_fields["is_valid"] = False
        confidence_scores["classification"] = 0.0

    # Align response shape with Project 5 DocumentAIAdapter contract (DownstreamDocumentExtractResponse)
    return JSONResponse(
        status_code=200,
        content={
            "request_id": req_id,
            "service": SERVICE_NAME,
            "status": "success",
            "mode": "real",
            "synthetic": True,
            "document_id": document_id,
            "document_type": document_type,
            "extracted_fields": extracted_fields,
            "confidence_scores": confidence_scores,
            "warnings": warnings,
        },
        headers={REQUEST_ID_HEADER: req_id},
    )


app = Starlette(
    routes=[
        Route("/health", health, methods=["GET"]),
        Route("/api/v1/extract", extract, methods=["POST"]),
    ]
)
