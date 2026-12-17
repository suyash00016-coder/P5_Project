"""Document Intelligence upload and inspection view (Phase 7)."""

from __future__ import annotations

import base64
from pathlib import PurePosixPath
from uuid import uuid4

import streamlit as st

from ui.client import FinAIPlatformClient
from ui.views.common import format_mode_badge, render_api_error

_EXTENSION_TO_MIME = {
    ".txt": "text/plain",
    ".json": "application/json",
    ".pdf": "application/pdf",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
}
_UI_ALLOWED_EXTENSIONS = set(_EXTENSION_TO_MIME.keys())


def build_document_payload(
    *,
    filename: str,
    raw_bytes: bytes,
    document_type: str,
    document_id: str,
) -> tuple[dict | None, str | None]:
    """Convert an uploaded synthetic file into a validated DocumentExtractRequest payload."""
    suffix = PurePosixPath(filename.strip()).suffix.lower()
    if suffix not in _UI_ALLOWED_EXTENSIONS:
        return None, (
            f"Unsupported file extension '{suffix}'. Allowed: {sorted(_UI_ALLOWED_EXTENSIONS)}."
        )

    mime = _EXTENSION_TO_MIME[suffix]
    if suffix in {".txt", ".json"}:
        try:
            text_content = raw_bytes.decode("utf-8")
        except UnicodeDecodeError:
            return None, "Text/JSON file must be UTF-8 encoded."
        if len(text_content) > 50_000:
            return None, "Uploaded text exceeds the 50,000-character backend limit."
        content_payload = text_content
    else:
        encoded = "base64:" + base64.b64encode(raw_bytes).decode("ascii")
        if len(encoded) > 50_000:
            return None, (
                "Uploaded PDF/image exceeds the backend's 50,000-character payload limit "
                "(~36 KB binary). Please use a smaller synthetic demonstration file."
            )
        content_payload = encoded

    if not content_payload.strip():
        return None, "Uploaded document is empty."

    return {
        "document_id": document_id,
        "document_type": document_type,
        "filename": filename.strip(),
        "content_type": mime,
        "content": content_payload,
        "metadata": {"source": "streamlit_document_ui"},
    }, None


def render_documents(client: FinAIPlatformClient, *, token: str) -> None:
    st.header("Document Intelligence (Project 1)")
    st.caption(
        "Upload synthetic demonstration PDF, PNG/JPG image, or UTF-8 text/JSON files. "
        "Uploaded raw files are never retained in Streamlit session state."
    )

    doc_type = st.selectbox(
        "Synthetic Document Category",
        ["synthetic_payslip", "synthetic_statement", "synthetic_invoice", "synthetic_id"],
    )
    doc_id = st.text_input("Synthetic Document ID", value=f"syn_doc_{uuid4().hex[:8]}")

    uploaded = st.file_uploader(
        "Upload Synthetic Document (.pdf, .png, .jpg, .jpeg, .txt, .json)",
        type=["pdf", "png", "jpg", "jpeg", "txt", "json"],
        accept_multiple_files=False,
    )

    if st.button("Extract Document Fields", type="primary"):
        if uploaded is None:
            st.warning("Please upload a synthetic document before extracting.")
            return

        raw_bytes = uploaded.getvalue()
        suffix = PurePosixPath(uploaded.name.strip()).suffix.lower()
        resolved_mime = _EXTENSION_TO_MIME.get(suffix, uploaded.type or "application/octet-stream")
        res = client.upload_document(
            token,
            filename=uploaded.name,
            raw_bytes=raw_bytes,
            content_type=resolved_mime,
            document_type=doc_type,
            document_id=doc_id.strip() or f"syn_doc_{uuid4().hex[:8]}",
        )
        del raw_bytes

        if not res.ok:
            render_api_error(res, "Document extraction failed")
            return

        data = res.data or {}
        extracted_fields = data.get("extracted_fields", {})
        st.success(f"Extraction succeeded | Request ID: `{res.request_id}`")

        c1, c2, c3 = st.columns(3)
        c1.metric(
            "Classification",
            str(extracted_fields.get("p1_classified_type") or data.get("document_type", "-")),
        )
        c2.metric(
            "Validation Status",
            str(extracted_fields.get("validation_status", "synthesized")),
        )
        c3.metric("Service Mode", format_mode_badge(str(data.get("service_mode", "mock"))))

        st.subheader("Extracted Fields")
        st.json(extracted_fields)

        if data.get("confidence_scores"):
            st.subheader("Confidence Scores")
            st.json(data["confidence_scores"])

        warnings = data.get("warnings") or []
        if warnings:
            st.warning("Warnings: " + " | ".join(str(w) for w in warnings))
