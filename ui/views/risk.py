"""Credit Risk Evaluation view using synthetic P5-to-P2 feature contracts (Phase 7)."""

from __future__ import annotations

from uuid import uuid4

import streamlit as st

from ui.client import FinAIPlatformClient
from ui.views.common import format_mode_badge, render_api_error


def render_risk(client: FinAIPlatformClient, *, token: str) -> None:
    st.header("Explainable Credit Risk Evaluation (Project 2)")
    st.warning(
        "**Educational Notice:** This form submits synthetic `SYN`-denominated inputs through "
        "a documented synthetic P5-to-P2 feature mapping. Outputs represent an educational "
        "risk score only — **never** a validated underwriting model or real loan approval/rejection."
    )

    with st.form("risk_evaluation_form"):
        c1, c2 = st.columns(2)
        with c1:
            case_id = st.text_input("Synthetic Case ID", value=f"syn_case_{uuid4().hex[:6]}")
            applicant_alias = st.text_input(
                "Synthetic Applicant Alias", value="Synthetic Applicant Alpha"
            )
            income = st.number_input("Monthly Synthetic Income (SYN)", min_value=1.0, value=6000.0)
            obligations = st.number_input(
                "Monthly Synthetic Obligations (SYN)", min_value=0.0, value=1200.0
            )
        with c2:
            utilization = st.slider(
                "Synthetic Credit Utilization", min_value=0.0, max_value=1.0, value=0.25, step=0.05
            )
            history_months = st.number_input(
                "Synthetic Credit History (Months)", min_value=0, max_value=600, value=36
            )
            requested_amount = st.number_input(
                "Requested Synthetic Amount (SYN)", min_value=1.0, value=15000.0
            )
            st.text_input("Currency", value="SYN", disabled=True)

        submitted = st.form_submit_button("Evaluate Educational Risk", type="primary")

    if not submitted:
        return

    payload = {
        "case_id": case_id.strip() or f"syn_case_{uuid4().hex[:6]}",
        "applicant_alias": applicant_alias.strip() or "Synthetic Applicant Alpha",
        "monthly_synthetic_income": float(income),
        "monthly_synthetic_obligations": float(obligations),
        "synthetic_credit_utilization": float(utilization),
        "synthetic_history_months": int(history_months),
        "requested_synthetic_amount": float(requested_amount),
        "currency": "SYN",
        "metadata": {"source": "streamlit_risk_ui"},
    }

    res = client.evaluate_risk(token, payload)
    if not res.ok:
        render_api_error(res, "Risk evaluation failed")
        return

    data = res.data or {}
    st.success(f"Risk evaluation complete | Request ID: `{res.request_id}`")

    m1, m2, m3 = st.columns(3)
    m1.metric("Educational Risk Score", f"{data.get('educational_risk_score', '-')} / 100")
    m2.metric("Risk Category", str(data.get("risk_category", "-")).upper())
    m3.metric("Service Mode", format_mode_badge(str(data.get("service_mode", "mock"))))

    st.subheader("Model Explanation")
    st.write(data.get("explanation", ""))

    factors = data.get("contributing_factors") or []
    if factors:
        st.subheader("Contributing Factors")
        for factor in factors:
            st.markdown(f"- {factor}")

    st.subheader("Submitted Input Summary")
    st.json(payload)

    st.info(
        "Limitation: Synthetic inputs and P5-to-P2 feature mapping are strictly for educational "
        "integration demonstration and do not constitute lending advice or automated approval."
    )
    if data.get("warnings"):
        st.warning("Warnings: " + " | ".join(str(w) for w in data["warnings"]))
