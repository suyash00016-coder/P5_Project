"""Configuration helpers for the Phase 7 Streamlit FinAI Assistant."""

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class UISettings:
    """Runtime UI settings sourced from environment variables with safe local defaults."""

    api_base_url: str = "http://127.0.0.1:8000"
    request_timeout_seconds: float = 65.0
    app_title: str = "Enterprise FinAI Integration Platform"


def get_ui_settings() -> UISettings:
    """Return UI configuration without embedding credentials."""
    base_url = os.environ.get("FINAI_API_BASE_URL", "http://127.0.0.1:8000").strip().rstrip("/")
    raw_timeout = os.environ.get("FINAI_UI_TIMEOUT_SECONDS", "65.0").strip()
    try:
        timeout = max(5.0, float(raw_timeout))
    except ValueError:
        timeout = 65.0
    return UISettings(
        api_base_url=base_url or "http://127.0.0.1:8000",
        request_timeout_seconds=timeout,
    )
