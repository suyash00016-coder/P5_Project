"""Multilingual text-based Voice AI Assistance view (Phase 7)."""

from __future__ import annotations

from uuid import uuid4

import streamlit as st

from ui.client import FinAIPlatformClient
from ui.views.common import format_mode_badge, render_api_error

_LANGUAGE_OPTIONS = {
    "en": "English (en)",
    "hi": "Hindi (hi)",
    "mr": "Marathi (mr)",
    "ta": "Tamil (ta — unsupported in real Project 3)",
    "te": "Telugu (te — unsupported in real Project 3)",
}


def render_voice(client: FinAIPlatformClient, *, token: str) -> None:
    st.header("Multilingual Voice Assistance (Project 3)")
    st.caption(
        "Text-based multilingual assistant supporting English (`en`), Hindi (`hi`), and "
        "Marathi (`mr`). Browser microphone streaming is not part of Phase 7."
    )

    with st.form("voice_assist_form"):
        c1, c2 = st.columns([2, 1])
        with c1:
            session_id = st.text_input("Synthetic Session ID", value=f"syn_sess_{uuid4().hex[:6]}")
        with c2:
            language = st.selectbox(
                "Language",
                options=list(_LANGUAGE_OPTIONS.keys()),
                format_func=lambda code: _LANGUAGE_OPTIONS[code],
            )
        query_text = st.text_area(
            "Query Text",
            value="What is EMI and how is it calculated?",
            height=100,
        )
        submitted = st.form_submit_button("Submit Query", type="primary")

    if not submitted:
        return

    if not query_text.strip():
        st.warning("Please enter a non-empty query.")
        return

    payload = {
        "session_id": session_id.strip() or f"syn_sess_{uuid4().hex[:6]}",
        "query_text": query_text.strip(),
        "language": language,
        "channel": "text",
        "metadata": {"source": "streamlit_voice_ui"},
    }
    res = client.assist_voice(token, payload)
    if not res.ok:
        if res.error_code == "UNSUPPORTED_LANGUAGE":
            st.warning(
                f"**Unsupported Language (`{language}`):** {res.error_message}  \n"
                f"Request ID: `{res.request_id}`"
            )
        else:
            render_api_error(res, "Voice assistance failed")
        return

    data = res.data or {}
    st.success(f"Response received | Request ID: `{res.request_id}`")

    m1, m2, m3 = st.columns(3)
    m1.metric("Returned Language", str(data.get("language", "-")))
    m2.metric("Intent / Status", str(data.get("intent_detected", "-")))
    m3.metric("Service Mode", format_mode_badge(str(data.get("service_mode", "mock"))))

    st.subheader("Assistant Response")
    st.write(data.get("response_text", ""))

    if data.get("warnings"):
        st.warning("Warnings: " + " | ".join(str(w) for w in data["warnings"]))
