"""Session state, JWT expiry tracking, and role-based UI capability helpers."""

from __future__ import annotations

import time
from collections.abc import MutableMapping
from typing import Any

from ui.client import APIResult

ALL_PAGES = (
    "Dashboard",
    "AI Assistant",
    "Document Intelligence",
    "Credit Risk Evaluation",
    "Voice Assistance",
    "Workflow Management",
    "Human Review",
    "Service Monitoring",
)

EXECUTION_PAGES = {
    "AI Assistant",
    "Document Intelligence",
    "Credit Risk Evaluation",
    "Voice Assistance",
}

ROLE_CAPABILITIES: dict[str, list[str]] = {
    "admin": [
        "Execute all four AI services & bounded onboarding workflows",
        "Submit Human Review decisions (APPROVE / REJECT) on non-self workflows",
        "Switch service execution modes (mock / real) in PostgreSQL",
        "Start and stop allowlisted wrapped services",
    ],
    "operator": [
        "Execute Document Intelligence, Risk AI, Voice AI, and Agentic Workflows",
        "Launch and cancel bounded onboarding workflows",
        "Submit Human Review decisions (APPROVE / REJECT) on non-self workflows",
        "View read-only service health, mode, and lifecycle status",
    ],
    "viewer": [
        "View Platform Dashboard & service availability",
        "Inspect workflow runs, execution steps, and human-review audit history",
        "View read-only service monitoring (cannot execute AI services or change modes)",
    ],
}


def init_session_state(state: MutableMapping[str, Any]) -> None:
    """Initialize required Streamlit session keys without storing credentials."""
    defaults: dict[str, Any] = {
        "auth_token": None,
        "auth_expires_at": None,
        "user_info": None,
        "active_page": "Dashboard",
        "auth_notice": None,
        "assistant_history": [],
    }
    for key, val in defaults.items():
        if key not in state:
            state[key] = val


def set_authenticated_session(
    state: MutableMapping[str, Any],
    *,
    token: str,
    expires_in_seconds: int,
    user_info: dict[str, Any],
    now_ts: float | None = None,
) -> None:
    """Persist JWT token, expiration deadline, and user profile in session state."""
    current = time.time() if now_ts is None else now_ts
    state["auth_token"] = token
    state["auth_expires_at"] = current + max(1, int(expires_in_seconds))
    state["user_info"] = dict(user_info)
    state["auth_notice"] = None
    state["active_page"] = "Dashboard"


def clear_session_state(
    state: MutableMapping[str, Any],
    *,
    notice: str | None = None,
) -> None:
    """Clear JWT and user credentials on logout or token expiration."""
    state["auth_token"] = None
    state["auth_expires_at"] = None
    state["user_info"] = None
    state["assistant_history"] = []
    state["active_page"] = "Dashboard"
    state["auth_notice"] = notice


def is_token_expired(
    state: MutableMapping[str, Any],
    *,
    now_ts: float | None = None,
) -> bool:
    """Return True if an active JWT is missing or has passed its expiration timestamp."""
    token = state.get("auth_token")
    expires_at = state.get("auth_expires_at")
    if not token or expires_at is None:
        return True
    current = time.time() if now_ts is None else now_ts
    return current >= float(expires_at)


def handle_api_result_auth(
    state: MutableMapping[str, Any],
    result: APIResult,
) -> bool:
    """Clear credentials and return True if backend returned 401 Unauthorized."""
    if result.unauthorized:
        clear_session_state(
            state,
            notice="Session expired or token rejected (HTTP 401). Please sign in again.",
        )
        return True
    return False


def get_user_role(state: MutableMapping[str, Any]) -> str:
    """Return normalized role string for the current authenticated user."""
    user_info = state.get("user_info") or {}
    return str(user_info.get("role") or "viewer").lower()


def visible_pages_for_role(role: str) -> list[str]:
    """Return sidebar pages permitted for the given RBAC role."""
    normalized = (role or "viewer").lower()
    if normalized in {"admin", "operator"}:
        return list(ALL_PAGES)
    return [page for page in ALL_PAGES if page not in EXECUTION_PAGES]
