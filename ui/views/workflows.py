"""Bounded Orchestrator Workflow Management view (Phase 7)."""

from __future__ import annotations

from uuid import uuid4

import streamlit as st

from ui.client import FinAIPlatformClient
from ui.session import get_user_role
from ui.views.common import render_api_error

_TERMINAL_STATES = {"COMPLETED", "FAILED", "CANCELLED", "REJECTED"}


def render_workflows(client: FinAIPlatformClient, *, token: str) -> None:
    role = get_user_role(st.session_state)
    can_execute = role in {"admin", "operator"}

    st.header("Workflow Management")
    st.caption(
        "Orchestrator states: `CREATED`, `VALIDATING`, `RUNNING`, `WAITING`, "
        "`COMPLETED`, `FAILED`, `CANCELLED`, `REJECTED`."
    )

    if can_execute:
        with st.expander("Launch New Synthetic Onboarding Workflow", expanded=False):
            with st.form("launch_workflow_form"):
                c1, c2 = st.columns(2)
                with c1:
                    case_ref = st.text_input("Case Reference (use CASE-001..CASE-028 in real P4)", value="CASE-001")
                    doc_id = st.text_input("Document ID", value=f"syn_wf_doc_{uuid4().hex[:6]}")
                    doc_type = st.selectbox(
                        "Document Type",
                        ["synthetic_payslip", "synthetic_statement", "synthetic_invoice", "synthetic_id"],
                    )
                    require_review = st.checkbox("Require Human Review Checkpoint", value=True)
                with c2:
                    obligations = st.number_input("Monthly Obligations (SYN)", min_value=0.0, value=1200.0)
                    utilization = st.slider("Credit Utilization", 0.0, 1.0, 0.25, 0.05)
                    history_months = st.number_input("History (Months)", min_value=0, max_value=600, value=36)
                    requested_amt = st.number_input("Requested Amount (SYN)", min_value=1.0, value=15000.0)

                doc_text = st.text_area(
                    "Synthetic Document Text",
                    value=(
                        "PAYSLIP\nEmployer: Synthetic Corp\nEmployee Name: Synthetic Applicant Alpha\n"
                        "Pay Period: 2026-03\nGross Pay: 5000.00\nDeductions: 500.00\nNet Pay: 4500.00"
                    ),
                    height=95,
                )
                summary_notes = st.text_input(
                    "Summary Notes",
                    value="Synthetic onboarding case submitted from Streamlit UI.",
                )
                include_voice = st.checkbox(
                    "Include Optional Voice Query (omitting leaves Voice AI stopped)",
                    value=False,
                )
                voice_lang = st.selectbox("Voice Query Language", ["en", "hi", "mr"])
                voice_query_text = st.text_input(
                    "Voice Query Text",
                    value="What is a fixed deposit?",
                )
                launch_btn = st.form_submit_button("Launch Workflow", type="primary")

            if launch_btn:
                payload: dict[str, object] = {
                    "workflow_type": "synthetic_onboarding_case",
                    "case_reference": case_ref.strip() or "CASE-001",
                    "document": {
                        "document_id": doc_id.strip() or f"syn_wf_{uuid4().hex[:6]}",
                        "document_type": doc_type,
                        "filename": "synthetic_onboarding.txt",
                        "content_type": "text/plain",
                        "content": doc_text,
                    },
                    "risk_features": {
                        "monthly_synthetic_obligations": float(obligations),
                        "synthetic_credit_utilization": float(utilization),
                        "synthetic_history_months": int(history_months),
                        "requested_synthetic_amount": float(requested_amt),
                        "currency": "SYN",
                    },
                    "summary_notes": summary_notes.strip() or "Synthetic onboarding workflow.",
                    "require_human_review": bool(require_review),
                }
                if include_voice and voice_query_text.strip():
                    payload["voice_query"] = {
                        "session_id": f"syn_wf_sess_{uuid4().hex[:6]}",
                        "query_text": voice_query_text.strip(),
                        "language": voice_lang,
                        "channel": "text",
                    }
                res = client.launch_workflow(token, payload)
                if res.ok and isinstance(res.data, dict):
                    st.success(
                        f"Workflow `{res.data.get('run_id')}` finished invocation with state "
                        f"`{res.data.get('current_state')}` | Request ID: `{res.request_id}`"
                    )
                else:
                    render_api_error(res, "Workflow launch failed")
    else:
        st.info("Viewer role: workflow inspection is permitted; workflow submission and cancellation are restricted.")

    st.subheader("Workflow Execution History")
    list_res = client.list_workflows(token, limit=50, offset=0)
    if not list_res.ok or not isinstance(list_res.data, dict):
        render_api_error(list_res, "Failed to load workflow history")
        return

    workflows = list_res.data.get("workflows", [])
    if not workflows:
        st.caption("No orchestrated workflows found.")
        return

    summary_rows = [
        {
            "Run ID": wf.get("run_id"),
            "Type": wf.get("workflow_type"),
            "State": wf.get("current_state"),
            "Status": wf.get("overall_status"),
            "Current Step": wf.get("current_step") or "-",
            "Error Code": wf.get("error_code") or "-",
            "Updated": str(wf.get("updated_at", ""))[:19],
        }
        for wf in workflows
    ]
    st.dataframe(summary_rows, use_container_width=True, hide_index=True)

    run_ids = [str(wf["run_id"]) for wf in workflows if wf.get("run_id")]
    selected_run_id = st.selectbox("Inspect Workflow Run", options=run_ids)
    detail_res = client.get_workflow(token, selected_run_id)
    if not detail_res.ok or not isinstance(detail_res.data, dict):
        render_api_error(detail_res, "Failed to fetch workflow detail")
        return

    detail = detail_res.data
    state = str(detail.get("current_state") or "")
    st.markdown(
        f"**Run ID:** `{detail.get('run_id')}` | **State:** `{state}` | "
        f"**Request ID:** `{detail.get('request_id')}`"
    )
    if detail.get("error_code"):
        st.error(f"{detail['error_code']}: {detail.get('error_message', '')}")

    steps = detail.get("steps") or []
    if steps:
        st.markdown("**Execution Steps:**")
        st.dataframe(
            [
                {
                    "Service": s.get("service_name"),
                    "Step": s.get("step_name"),
                    "Status": s.get("status"),
                    "Retries": s.get("retry_count", 0),
                    "Error Code": s.get("error_code") or "-",
                    "Output Summary": s.get("output_summary") or "-",
                }
                for s in steps
            ],
            use_container_width=True,
            hide_index=True,
        )

    if detail.get("consolidated_output"):
        st.markdown("**Consolidated Result:**")
        st.json(detail["consolidated_output"])

    if can_execute and state not in _TERMINAL_STATES:
        if st.button(f"Cancel Workflow {selected_run_id}", type="secondary"):
            cancel_res = client.cancel_workflow(token, selected_run_id)
            if cancel_res.ok:
                st.success(f"Workflow `{selected_run_id}` cancelled.")
                st.rerun()
            else:
                render_api_error(cancel_res, "Workflow cancellation failed")
