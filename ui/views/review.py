"""Human Review and Workflow Resume view (Phase 7)."""

from __future__ import annotations

import streamlit as st

from ui.client import FinAIPlatformClient
from ui.session import get_user_role
from ui.views.common import render_api_error


def render_review(client: FinAIPlatformClient, *, token: str) -> None:
    role = get_user_role(st.session_state)
    can_review = role in {"admin", "operator"}

    st.header("Human Review Checkpoint")
    if can_review:
        st.caption(
            "Inspect `WAITING` workflows and submit `APPROVE` or `REJECT`. "
            "Self-approval is blocked by Project 5 RBAC (use a different reviewer account)."
        )
    else:
        st.info("Viewer role: inspect workflows awaiting review and review audit history (read-only).")

    list_res = client.list_workflows(token, limit=50, offset=0)
    if not list_res.ok or not isinstance(list_res.data, dict):
        render_api_error(list_res, "Failed to load workflows")
        return

    workflows = list_res.data.get("workflows", [])
    waiting_runs = [wf for wf in workflows if wf.get("current_state") == "WAITING"]
    reviewed_runs = [wf for wf in workflows if wf.get("review_decision") is not None]

    st.subheader(f"Awaiting Human Review ({len(waiting_runs)})")
    if waiting_runs:
        selected_id = st.selectbox(
            "Select WAITING Workflow",
            options=[str(w["run_id"]) for w in waiting_runs],
        )
        detail_res = client.get_workflow(token, selected_id)
        if detail_res.ok and isinstance(detail_res.data, dict):
            detail = detail_res.data
            st.json(detail.get("consolidated_output") or {})

            if can_review:
                notes = st.text_input("Optional Review Notes", key=f"notes_{selected_id}")
                c1, c2 = st.columns(2)
                with c1:
                    if st.button("APPROVE", type="primary", use_container_width=True):
                        rev_res = client.review_workflow(
                            token, selected_id, decision="APPROVE", notes=notes
                        )
                        if rev_res.ok:
                            st.success(f"Approved `{selected_id}` (`COMPLETED`).")
                            st.rerun()
                        else:
                            render_api_error(rev_res, "Approval failed")
                with c2:
                    if st.button("REJECT", type="secondary", use_container_width=True):
                        rev_res = client.review_workflow(
                            token, selected_id, decision="REJECT", notes=notes
                        )
                        if rev_res.ok:
                            st.success(f"Rejected `{selected_id}` (`REJECTED`).")
                            st.rerun()
                        else:
                            render_api_error(rev_res, "Rejection failed")
        elif not detail_res.ok:
            render_api_error(detail_res, "Failed to load workflow detail")
    else:
        st.caption("No workflows are currently in `WAITING` state.")

    st.divider()
    st.subheader("Completed Review History")
    if reviewed_runs:
        st.dataframe(
            [
                {
                    "Run ID": wf.get("run_id"),
                    "Final State": wf.get("current_state"),
                    "Decision": wf.get("review_decision"),
                    "Reviewer": wf.get("reviewer_username") or "-",
                    "Reviewed At": str(wf.get("reviewed_at") or "")[:19],
                    "Notes": wf.get("review_notes") or "-",
                }
                for wf in reviewed_runs
            ],
            use_container_width=True,
            hide_index=True,
        )
    else:
        st.caption("No completed human reviews recorded yet.")
