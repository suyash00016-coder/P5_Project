"""Deterministic FinAI Assistant conversational interface view (Phase 7)."""

from __future__ import annotations

import streamlit as st

from ui.assistant_router import OPERATION_LABELS, dispatch_assistant_operation
from ui.client import FinAIPlatformClient


def render_assistant(client: FinAIPlatformClient, *, token: str) -> None:
    st.header("FinAI Assistant")
    st.caption(
        "Deterministic request router to Project 5 AI services. Choose an explicit operation and "
        "provide synthetic request inputs."
    )

    operation = st.selectbox(
        "Operation",
        options=list(OPERATION_LABELS.keys()),
        format_func=lambda k: OPERATION_LABELS[k],
    )

    params: dict[str, object] = {}
    if operation == "document_extraction":
        col1, col2 = st.columns(2)
        with col1:
            params["document_type"] = st.selectbox(
                "Document Type",
                ["synthetic_payslip", "synthetic_statement", "synthetic_invoice", "synthetic_id"],
            )
        with col2:
            params["filename"] = st.text_input("Synthetic Filename", value="synthetic_input.txt")
        prompt_label = "Synthetic document text to extract"
        default_prompt = (
            "PAYSLIP\nEmployer: Synthetic Corp\nEmployee Name: Synthetic Applicant Alpha\n"
            "Pay Period: 2026-03\nGross Pay: 5000.00\nDeductions: 500.00\nNet Pay: 4500.00"
        )
    elif operation == "risk_evaluation":
        c1, c2, c3 = st.columns(3)
        with c1:
            params["monthly_synthetic_income"] = st.number_input(
                "Monthly Income (SYN)", min_value=1.0, value=6000.0, step=250.0
            )
            params["monthly_synthetic_obligations"] = st.number_input(
                "Monthly Obligations (SYN)", min_value=0.0, value=1200.0, step=100.0
            )
        with c2:
            params["synthetic_credit_utilization"] = st.slider(
                "Credit Utilization", min_value=0.0, max_value=1.0, value=0.25, step=0.05
            )
            params["synthetic_history_months"] = int(
                st.number_input("History (Months)", min_value=0, max_value=600, value=36)
            )
        with c3:
            params["requested_synthetic_amount"] = st.number_input(
                "Requested Amount (SYN)", min_value=100.0, value=15000.0, step=500.0
            )
            params["applicant_alias"] = st.text_input(
                "Applicant Alias", value="Synthetic Applicant Alpha"
            )
        prompt_label = "Evaluation Note (synthetic reference)"
        default_prompt = "Evaluate educational credit risk for synthetic applicant scenario."
    elif operation == "agentic_workflow":
        c1, c2 = st.columns(2)
        with c1:
            params["case_reference"] = st.text_input("Seeded Case Reference", value="CASE-001")
            params["risk_category"] = st.selectbox(
                "Risk Category", ["low", "moderate", "elevated", "high"]
            )
        with c2:
            params["educational_risk_score"] = st.number_input(
                "Educational Risk Score", min_value=0.0, max_value=100.0, value=25.0
            )
            params["require_human_review"] = st.checkbox("Require Human Review", value=True)
        prompt_label = "Case Summary Notes"
        default_prompt = "Run deterministic bounded case review check for synthetic case CASE-001."
    else:
        params["language"] = st.selectbox(
            "Language (Project 3 supports en, hi, mr)",
            ["en", "hi", "mr", "ta", "te"],
            help="Selecting 'ta' or 'te' demonstrates Project 3's explicit unsupported-language error.",
        )
        prompt_label = "Text Query"
        default_prompt = "What is EMI and how is it calculated?"

    user_request = st.text_area(prompt_label, value=default_prompt, height=110)

    col_run, col_clear = st.columns([1, 5])
    with col_run:
        submitted = st.button("Send Request", type="primary")
    with col_clear:
        if st.button("Clear Conversation"):
            st.session_state["assistant_history"] = []
            st.rerun()

    if submitted:
        record = dispatch_assistant_operation(
            client,
            token=token,
            operation=operation,
            user_request=user_request,
            params=params,
        )
        history = list(st.session_state.get("assistant_history", []))
        history.insert(0, record)
        st.session_state["assistant_history"] = history[:20]

    st.divider()
    st.subheader("Assistant Turn History")
    history = st.session_state.get("assistant_history", [])
    if not history:
        st.caption("No assistant turns executed in this session yet.")
        return

    for idx, turn in enumerate(history):
        with st.container(border=True):
            st.markdown(
                f"**Turn #{len(history) - idx}** | **Operation:** `{turn.selected_operation}` | "
                f"**Status:** `{turn.status.upper()}` | **Request ID:** `{turn.request_id}`"
            )
            st.text(f"Request: {turn.user_request[:240]}")
            if turn.status == "success" and turn.result_data:
                st.json(turn.result_data)
                if turn.warnings:
                    st.warning("Warnings: " + " | ".join(str(w) for w in turn.warnings))
            else:
                st.error(f"{turn.error_code or 'ERROR'}: {turn.error_message}")
