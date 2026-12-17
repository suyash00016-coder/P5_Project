"""Main Platform Dashboard view (Phase 7)."""

from __future__ import annotations

import streamlit as st

from ui.client import FinAIPlatformClient
from ui.session import ROLE_CAPABILITIES, get_user_role, visible_pages_for_role
from ui.views.common import render_api_error


def render_dashboard(client: FinAIPlatformClient, *, token: str) -> None:
    user_info = st.session_state.get("user_info") or {}
    role = get_user_role(st.session_state)
    username = user_info.get("username", "user")

    st.header("Enterprise FinAI Integration Platform")
    st.info(
        "**Educational Synthetic-Data Prototype:** Use synthetic data only. "
        "This interface communicates exclusively with Project 5 FastAPI."
    )

    col_user, col_role = st.columns([2, 3])
    with col_user:
        st.subheader(f"Welcome, {username}")
        st.caption(f"Authenticated Role: **{role.upper()}**")
    with col_role:
        st.markdown("**Permitted Capabilities:**")
        for cap in ROLE_CAPABILITIES.get(role, []):
            st.markdown(f"- {cap}")

    st.divider()

    # Service availability & registry summary
    st.subheader("Service Availability")
    health_res = client.get_health(token=token)
    services_res = client.list_services(token)

    health_map: dict[str, dict] = {}
    if health_res.ok and isinstance(health_res.data, dict):
        st.caption(
            f"Platform Health: **{health_res.data.get('status', 'unknown')}** | "
            f"Database: **{health_res.data.get('database', 'unknown')}** | "
            f"Request ID: `{health_res.request_id}`"
        )
        for dep in health_res.data.get("dependencies", []):
            if isinstance(dep, dict) and dep.get("service_name"):
                health_map[dep["service_name"]] = dep
    elif not health_res.ok:
        render_api_error(health_res, "Health check warning")

    if services_res.ok and isinstance(services_res.data, dict):
        rows = []
        for svc in services_res.data.get("services", []):
            name = svc.get("service_name", "")
            dep = health_map.get(name, {})
            rows.append(
                {
                    "Service": name,
                    "Mode": svc.get("mode", "unknown"),
                    "Enabled": "Yes" if svc.get("enabled") else "Disabled",
                    "Health": dep.get("status", "unknown"),
                }
            )
        st.dataframe(rows, use_container_width=True, hide_index=True)
    else:
        render_api_error(services_res, "Could not load registered services")

    st.divider()

    # Recent workflows and status summary
    st.subheader("Recent Workflow Executions")
    wf_res = client.list_workflows(token, limit=25, offset=0)
    if wf_res.ok and isinstance(wf_res.data, dict):
        workflows = wf_res.data.get("workflows", [])
        counts: dict[str, int] = {}
        for wf in workflows:
            state = str(wf.get("current_state") or "UNKNOWN")
            counts[state] = counts.get(state, 0) + 1

        m1, m2, m3, m4 = st.columns(4)
        m1.metric("Total Runs (Loaded)", len(workflows))
        m2.metric("WAITING Review", counts.get("WAITING", 0))
        m3.metric("COMPLETED", counts.get("COMPLETED", 0))
        m4.metric("FAILED / REJECTED", counts.get("FAILED", 0) + counts.get("REJECTED", 0))

        if workflows:
            preview = [
                {
                    "Run ID": wf.get("run_id"),
                    "Workflow": wf.get("workflow_type"),
                    "State": wf.get("current_state"),
                    "Review Decision": wf.get("review_decision") or "-",
                    "Created At": str(wf.get("created_at", ""))[:19],
                }
                for wf in workflows[:8]
            ]
            st.dataframe(preview, use_container_width=True, hide_index=True)
        else:
            st.caption("No orchestrated workflow runs recorded yet.")
    else:
        render_api_error(wf_res, "Could not load workflow executions")

    st.divider()

    # Quick access links
    st.subheader("Quick Access to AI Capabilities")
    permitted = set(visible_pages_for_role(role))
    quick_targets = [
        ("Document Intelligence", "Analyze synthetic PDF/image/text documents (P1)"),
        ("Credit Risk Evaluation", "Run educational credit-risk scoring (P2)"),
        ("Voice Assistance", "Query multilingual financial FAQ in en/hi/mr (P3)"),
        ("Workflow Management", "Launch or inspect bounded cross-service workflows"),
    ]
    cols = st.columns(4)
    for col, (page_name, desc) in zip(cols, quick_targets):
        with col:
            disabled = page_name not in permitted
            if st.button(page_name, key=f"quick_{page_name}", disabled=disabled, use_container_width=True):
                st.session_state["active_page"] = page_name
                st.rerun()
            st.caption(desc if not disabled else f"Restricted for {role} role")
