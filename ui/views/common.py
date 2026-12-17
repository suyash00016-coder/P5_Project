"""Shared Streamlit rendering helpers for normalized backend responses and errors."""

from __future__ import annotations

from typing import Any

import streamlit as st

from ui.client import APIResult
from ui.session import handle_api_result_auth


def render_api_error(result: APIResult, context_label: str = "Request failed") -> None:
    """Display standardized error envelope details and handle 401 session expiry."""
    if handle_api_result_auth(st.session_state, result):
        st.error(st.session_state.get("auth_notice") or "Authentication required.")
        st.rerun()
        return

    code = result.error_code or f"HTTP_{result.status_code}"
    msg = result.error_message or "Unknown platform error."
    st.error(f"**{context_label} (`{code}`):** {msg}  \nRequest ID: `{result.request_id}`")


def format_mode_badge(mode: str) -> str:
    """Return clean text badge indicating mock vs real execution mode."""
    return "REAL (Wrapped AI)" if mode == "real" else "MOCK (Synthetic Stub)"


def safe_extract_warnings(data: dict[str, Any] | None) -> list[str]:
    if not isinstance(data, dict):
        return []
    warnings = data.get("warnings")
    return [str(w) for w in warnings] if isinstance(warnings, list) else []
