"""Role-controlled Service Monitoring and Lifecycle Control view (Phase 7)."""

from __future__ import annotations

import streamlit as st

from ui.client import FinAIPlatformClient
from ui.session import get_user_role
from ui.views.common import render_api_error


def render_monitoring(client: FinAIPlatformClient, *, token: str) -> None:
    role = get_user_role(st.session_state)
    is_admin = role == "admin"

    st.header("Service Monitoring & Mode Control")
    if is_admin:
        st.caption(
            "Admin controls enabled: switch PostgreSQL-persisted `mock`/`real` mode and "
            "start/stop allowlisted wrapped services safely."
        )
    else:
        st.info(
            f"Role `{role}`: read-only monitoring permitted. Mode selection and lifecycle "
            "start/stop controls are restricted to Admin users."
        )

    services_res = client.list_services(token)
    lifecycle_res = client.list_lifecycle_services(token)
    health_res = client.get_health(token=token)

    if not services_res.ok:
        render_api_error(services_res, "Failed to load Service Registry")
        return
    if not lifecycle_res.ok:
        render_api_error(lifecycle_res, "Failed to load Service Lifecycle status")
        return

    lifecycle_map = {
        item["service_name"]: item
        for item in (lifecycle_res.data or {}).get("services", [])
        if isinstance(item, dict) and item.get("service_name")
    }
    health_map = {
        item["service_name"]: item
        for item in (health_res.data or {}).get("dependencies", [])
        if isinstance(item, dict) and item.get("service_name")
    }

    rows = []
    registry_services = (services_res.data or {}).get("services", [])
    for svc in registry_services:
        name = str(svc.get("service_name", ""))
        lc = lifecycle_map.get(name, {})
        dep = health_map.get(name, {})
        rows.append(
            {
                "Service": name,
                "Mode": svc.get("mode", "-"),
                "Enabled": "Yes" if svc.get("enabled") else "No",
                "Lifecycle State": lc.get("state", "UNKNOWN"),
                "Managed PID": lc.get("pid") or "-",
                "Port": lc.get("port") or "-",
                "Health": dep.get("status", "unknown"),
                "Base URL": svc.get("base_url", "-"),
            }
        )

    st.dataframe(rows, use_container_width=True, hide_index=True)

    if not is_admin:
        return

    st.divider()
    st.subheader("Admin Service Controls")
    service_names = [str(svc["service_name"]) for svc in registry_services if svc.get("service_name")]
    if not service_names:
        return

    selected_service = st.selectbox("Select Registered Service", options=service_names)
    current_svc = next((s for s in registry_services if s["service_name"] == selected_service), {})
    current_mode = str(current_svc.get("mode", "mock"))
    current_lc = lifecycle_map.get(selected_service, {})

    c_mode, c_start, c_stop = st.columns(3)
    with c_mode:
        target_mode = st.radio(
            "Execution Mode",
            options=["mock", "real"],
            index=0 if current_mode == "mock" else 1,
            horizontal=True,
        )
        if st.button("Apply Mode Change", type="primary", use_container_width=True):
            res = client.set_service_mode(token, selected_service, target_mode)
            if res.ok:
                st.success(
                    f"Updated `{selected_service}` to `{target_mode}` mode | Request ID: `{res.request_id}`"
                )
                st.rerun()
            else:
                render_api_error(res, "Mode change failed")

    with c_start:
        st.caption(f"Current Lifecycle: `{current_lc.get('state', 'STOPPED')}`")
        if st.button("Start Real Wrapper", use_container_width=True):
            res = client.start_service(token, selected_service)
            if res.ok:
                st.success(f"Started `{selected_service}` wrapper.")
                st.rerun()
            else:
                render_api_error(res, "Service start failed")

    with c_stop:
        st.caption(f"Managed PID: `{current_lc.get('pid') or 'None'}`")
        if st.button("Stop Managed Wrapper", use_container_width=True):
            res = client.stop_service(token, selected_service)
            if res.ok:
                st.success(f"Stopped `{selected_service}` wrapper.")
                st.rerun()
            else:
                render_api_error(res, "Service stop failed")
