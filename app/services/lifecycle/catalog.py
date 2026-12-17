"""Controlled allowlist catalog loader for Phase 6B real service wrappers."""

import json
import re
from pathlib import Path
from typing import Any

from app.services.lifecycle.exceptions import LifecycleConfigurationError
from app.services.lifecycle.models import ServiceRuntimeSpec

ALLOWLISTED_SERVICES = frozenset(
    {
        "document-intelligence",
        "risk-ai",
        "voice-ai",
        "agentic-workflow",
    }
)

_ALLOWED_HOSTS = frozenset({"127.0.0.1", "localhost"})
_MODULE_RE = re.compile(r"^[A-Za-z0-9_.]+:[A-Za-z0-9_]+$")


def _validate_spec(service_name: str, raw: dict[str, Any]) -> ServiceRuntimeSpec:
    if service_name not in ALLOWLISTED_SERVICES:
        raise LifecycleConfigurationError(
            f"Service '{service_name}' is not in the Phase 6B allowlist.",
            service_name=service_name,
        )

    python_executable = str(raw.get("python_executable", "")).strip()
    working_directory = str(raw.get("working_directory", "")).strip()
    module = str(raw.get("module", "")).strip()
    host = str(raw.get("host", "127.0.0.1")).strip()
    health_path = str(raw.get("health_path", "/health")).strip()

    if not python_executable or not working_directory:
        raise LifecycleConfigurationError(
            f"Missing executable or working directory for '{service_name}'.",
            service_name=service_name,
        )
    if not _MODULE_RE.match(module):
        raise LifecycleConfigurationError(
            f"Invalid ASGI module specification for '{service_name}'.",
            service_name=service_name,
        )
    if host not in _ALLOWED_HOSTS:
        raise LifecycleConfigurationError(
            f"Lifecycle host for '{service_name}' must be loopback ('127.0.0.1' or 'localhost').",
            service_name=service_name,
        )
    if not health_path.startswith("/"):
        raise LifecycleConfigurationError(
            f"Health path for '{service_name}' must start with '/'.",
            service_name=service_name,
        )

    try:
        port = int(raw["port"])
        startup_timeout = float(raw.get("startup_timeout_seconds", 15.0))
        poll_interval = float(raw.get("poll_interval_seconds", 0.25))
        stop_timeout = float(raw.get("stop_timeout_seconds", 5.0))
    except (KeyError, TypeError, ValueError) as exc:
        raise LifecycleConfigurationError(
            f"Invalid numeric lifecycle setting for '{service_name}'.",
            service_name=service_name,
        ) from exc

    if not (1024 <= port <= 65535):
        raise LifecycleConfigurationError(
            f"Port for '{service_name}' must be between 1024 and 65535.",
            service_name=service_name,
        )
    if startup_timeout <= 0 or poll_interval <= 0 or stop_timeout <= 0:
        raise LifecycleConfigurationError(
            f"Timeouts and intervals for '{service_name}' must be positive.",
            service_name=service_name,
        )

    raw_env = raw.get("env", {})
    if not isinstance(raw_env, dict):
        raise LifecycleConfigurationError(
            f"Environment overrides for '{service_name}' must be a mapping.",
            service_name=service_name,
        )
    clean_env = {str(k): str(v) for k, v in raw_env.items()}

    return ServiceRuntimeSpec(
        service_name=service_name,
        python_executable=python_executable,
        working_directory=working_directory,
        module=module,
        host=host,
        port=port,
        health_path=health_path,
        startup_timeout_seconds=startup_timeout,
        poll_interval_seconds=poll_interval,
        stop_timeout_seconds=stop_timeout,
        env=clean_env,
    )


def load_lifecycle_catalog(config_path: str | Path) -> dict[str, ServiceRuntimeSpec]:
    """Load and validate allowlisted service lifecycle specs from JSON."""
    path = Path(config_path)
    if not path.is_absolute():
        project_root = Path(__file__).resolve().parents[3]
        path = project_root / path

    if not path.exists():
        raise LifecycleConfigurationError(
            f"Lifecycle configuration file not found at configured path: {path.name}"
        )

    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise LifecycleConfigurationError("Failed to parse lifecycle configuration file.") from exc

    services_raw = payload.get("services")
    if not isinstance(services_raw, dict):
        raise LifecycleConfigurationError("Lifecycle configuration must contain a 'services' map.")

    catalog: dict[str, ServiceRuntimeSpec] = {}
    for service_name, raw_spec in services_raw.items():
        if not isinstance(raw_spec, dict):
            raise LifecycleConfigurationError(
                f"Lifecycle entry for '{service_name}' must be an object.",
                service_name=str(service_name),
            )
        spec = _validate_spec(str(service_name), raw_spec)
        catalog[spec.service_name] = spec

    return catalog
