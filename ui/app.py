"""Main Streamlit FinAI Assistant web interface communicating exclusively with Project 5 API."""

from __future__ import annotations

import sys
from pathlib import Path

# Ensure repository root is importable when launched via `streamlit run ui/app.py`
_PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

import streamlit as st  # noqa: E402

from ui.client import FinAIPlatformClient  # noqa: E402
from ui.config import get_ui_settings  # noqa: E402
from ui.session import (  # noqa: E402
    clear_session_state,
    get_user_role,
    init_session_state,
    is_token_expired,
    set_authenticated_session,
    visible_pages_for_role,
)
from ui.views.assistant import render_assistant  # noqa: E402
from ui.views.dashboard import render_dashboard  # noqa: E402
from ui.views.documents import render_documents  # noqa: E402
from ui.views.monitoring import render_monitoring  # noqa: E402
from ui.views.review import render_review  # noqa: E402
from ui.views.risk import render_risk  # noqa: E402
from ui.views.voice import render_voice  # noqa: E402
from ui.views.workflows import render_workflows  # noqa: E402


def _get_client() -> FinAIPlatformClient:
    injected = st.session_state.get("_injected_client")
    if isinstance(injected, FinAIPlatformClient):
        return injected
    return FinAIPlatformClient(get_ui_settings())


def _render_login(client: FinAIPlatformClient) -> bool:
    settings = get_ui_settings()
    st.title("Enterprise FinAI Integration Platform")
    st.caption(f"Connected Backend: `{settings.api_base_url}` | Educational Synthetic Prototype")

    if st.session_state.get("auth_notice"):
        st.warning(st.session_state["auth_notice"])

    with st.form("login_form"):
        st.subheader("Sign In")
        username = st.text_input("Username", key="login_username_input")
        password = st.text_input("Password", type="password", key="login_password_input")
        submitted = st.form_submit_button("Sign In", type="primary")

    if not submitted:
        return False

    if not username.strip() or not password:
        st.error("Username and password are required.")
        return False

    login_res = client.login(username.strip(), password)
    if not login_res.ok or not isinstance(login_res.data, dict):
        st.error(
            f"**Sign in failed (`{login_res.error_code or 'AUTH_ERROR'}`):** "
            f"{login_res.error_message}"
        )
        return False

    token = str(login_res.data.get("access_token") or "")
    expires_in = int(login_res.data.get("expires_in_seconds") or 1800)
    me_res = client.get_me(token)
    if not me_res.ok or not isinstance(me_res.data, dict):
        st.error(
            f"**Profile verification failed (`{me_res.error_code or 'AUTH_ERROR'}`):** "
            f"{me_res.error_message}"
        )
        return False

    set_authenticated_session(
        st.session_state,
        token=token,
        expires_in_seconds=expires_in,
        user_info=me_res.data,
    )
    return True


def main() -> None:
    st.set_page_config(
        page_title="FinAI Integration Platform",
        layout="wide",
    )
    init_session_state(st.session_state)
    client = _get_client()

    if st.session_state.get("auth_token") and is_token_expired(st.session_state):
        clear_session_state(
            st.session_state,
            notice="Your session token has expired. Please sign in again.",
        )

    token = st.session_state.get("auth_token")
    if not token:
        login_slot = st.empty()
        with login_slot.container():
            logged_in = _render_login(client)
        if not logged_in:
            return
        login_slot.empty()
        token = st.session_state.get("auth_token")
        if not token:
            return

    role = get_user_role(st.session_state)
    user_info = st.session_state.get("user_info") or {}
    permitted_pages = visible_pages_for_role(role)

    with st.sidebar:
        st.title("FinAI Platform")
        st.markdown(f"**User:** `{user_info.get('username', 'user')}`")
        st.markdown(f"**Role:** `{role.upper()}`")
        st.divider()

        current_page = st.session_state.get("active_page", "Dashboard")
        if current_page not in permitted_pages:
            current_page = permitted_pages[0]

        selected_page = st.radio(
            "Navigation",
            options=permitted_pages,
            index=permitted_pages.index(current_page),
            key="sidebar_navigation_radio",
        )
        st.session_state["active_page"] = selected_page

        st.divider()
        st.button(
            "Logout",
            key="sidebar_logout_btn",
            use_container_width=True,
            on_click=clear_session_state,
            args=(st.session_state,),
            kwargs={"notice": "Signed out cleanly."},
        )

    renderers = {
        "Dashboard": render_dashboard,
        "AI Assistant": render_assistant,
        "Document Intelligence": render_documents,
        "Credit Risk Evaluation": render_risk,
        "Voice Assistance": render_voice,
        "Workflow Management": render_workflows,
        "Human Review": render_review,
        "Service Monitoring": render_monitoring,
    }
    page_fn = renderers.get(selected_page, render_dashboard)
    page_fn(client, token=token)


if __name__ == "__main__":
    main()
