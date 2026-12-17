"""Windows-compatible on-demand Service Lifecycle Manager with strict process safety."""

import asyncio
import logging
import os
import socket
import subprocess
import time
from collections.abc import Awaitable, Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.db.models import AuditEvent
from app.observability.logging import log_event
from app.services.lifecycle.catalog import load_lifecycle_catalog
from app.services.lifecycle.exceptions import (
    LifecycleConfigurationError,
    LifecycleNotManagedError,
    LifecyclePortConflictError,
    LifecycleServiceNotConfiguredError,
    LifecycleStartupError,
)
from app.services.lifecycle.models import (
    ManagedProcess,
    ServiceLifecycleStatus,
    ServiceRuntimeSpec,
)
from app.services.registry import get_service, list_services, require_enabled_service

PopenFactory = Callable[[list[str], str, dict[str, str]], Any]
PortProbeFn = Callable[[str, int], bool]
HealthProbeFn = Callable[[ServiceRuntimeSpec, str], Awaitable[bool]]

WORKFLOW_BASE_SERVICES: dict[str, tuple[str, ...]] = {
    "synthetic_onboarding_case": ("document-intelligence", "risk-ai", "agentic-workflow"),
}


def _default_port_in_use(host: str, port: int) -> bool:
    """Return True if a local TCP socket is currently accepting connections on host:port."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.35)
        return sock.connect_ex((host, port)) == 0


def _default_popen_factory(
    args: list[str],
    cwd: str,
    env: dict[str, str],
) -> subprocess.Popen[bytes]:
    """Spawn a wrapped AI service with standard OS isolation and no pipe deadlock."""
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    return subprocess.Popen(
        args,
        cwd=cwd,
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=creationflags,
    )


async def _default_health_probe(spec: ServiceRuntimeSpec, request_id: str) -> bool:
    """Probe a managed wrapper's /health endpoint expecting HTTP 200 and healthy status."""
    headers = {"X-Request-ID": request_id} if request_id else {}
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(2.0, connect=1.0)) as client:
            resp = await client.get(spec.health_url, headers=headers)
        if resp.status_code != 200:
            return False
        payload = resp.json()
        return payload.get("status") == "healthy"
    except Exception:  # noqa: BLE001
        return False


class ServiceLifecycleManager:
    """Coordinates on-demand startup, health polling, crash detection, and safe shutdown."""

    def __init__(
        self,
        settings: Settings,
        *,
        catalog: dict[str, ServiceRuntimeSpec] | None = None,
        popen_factory: PopenFactory | None = None,
        port_in_use_fn: PortProbeFn | None = None,
        health_probe_fn: HealthProbeFn | None = None,
    ) -> None:
        self._enforce_single_worker(settings)
        self.settings = settings
        self.catalog = (
            dict(catalog)
            if catalog is not None
            else load_lifecycle_catalog(settings.lifecycle_config_path)
        )
        self._using_default_spawner = popen_factory is None
        self._popen_factory = popen_factory or _default_popen_factory
        self._port_in_use = port_in_use_fn or _default_port_in_use
        self._health_probe = health_probe_fn or _default_health_probe
        self._locks: dict[str, asyncio.Lock] = {
            name: asyncio.Lock() for name in self.catalog
        }
        self._managed: dict[str, ManagedProcess] = {
            name: ManagedProcess(spec=spec, state="STOPPED")
            for name, spec in self.catalog.items()
        }

    @staticmethod
    def _enforce_single_worker(settings: Settings) -> None:
        """Reject multi-worker deployments where in-memory process tracking would split."""
        if settings.lifecycle_workers > 1:
            raise LifecycleConfigurationError(
                "In-memory ServiceLifecycleManager supports single-worker execution only "
                "(lifecycle_workers=1)."
            )
        raw_env_workers = os.environ.get("WEB_CONCURRENCY", "").strip()
        if raw_env_workers:
            try:
                if int(raw_env_workers) > 1:
                    raise LifecycleConfigurationError(
                        "In-memory ServiceLifecycleManager is incompatible with "
                        "WEB_CONCURRENCY > 1."
                    )
            except ValueError as exc:
                raise LifecycleConfigurationError(
                    "WEB_CONCURRENCY must be an integer when set."
                ) from exc

    def _require_spec(self, service_name: str) -> ServiceRuntimeSpec:
        spec = self.catalog.get(service_name)
        if spec is None:
            raise LifecycleServiceNotConfiguredError(service_name)
        return spec

    def _get_lock(self, service_name: str) -> asyncio.Lock:
        lock = self._locks.get(service_name)
        if lock is None:
            lock = asyncio.Lock()
            self._locks[service_name] = lock
        return lock

    @staticmethod
    def _record_audit_event(
        db: Session | None,
        *,
        action: str,
        target: str,
        outcome: str,
        request_id: str,
        actor_id: int | None = None,
    ) -> None:
        """Persist lifecycle audit events without breaking operations on transient audit errors."""
        if db is None:
            return
        try:
            event = AuditEvent(
                actor_id=actor_id,
                action=action,
                target=target,
                outcome=outcome,
                timestamp=datetime.now(timezone.utc),
                request_id=request_id or "lifecycle-system",
                run_id=None,
            )
            db.add(event)
            db.commit()
        except SQLAlchemyError:
            db.rollback()
            log_event(
                logging.WARNING,
                "lifecycle.audit_write_failed",
                service=target,
                operation=action,
                status="error",
                request_id=request_id or "lifecycle-system",
            )

    def _sync_exit_state(
        self,
        entry: ManagedProcess,
        *,
        db: Session | None = None,
        request_id: str = "lifecycle-system",
        actor_id: int | None = None,
    ) -> None:
        """Detect unexpected process exits using the tracked child Popen handle."""
        proc = entry.process
        if proc is None:
            return
        exit_code = proc.poll()
        if exit_code is None:
            return

        if entry.state in {"RUNNING", "STARTING"}:
            entry.state = "UNAVAILABLE"
            entry.last_error = f"Managed process exited unexpectedly with code {exit_code}."
            entry.process = None
            entry.pid = None
            log_event(
                logging.ERROR,
                "lifecycle.service_crash_detected",
                service=entry.spec.service_name,
                operation="lifecycle_monitor",
                status="unavailable",
                error_code="SERVICE_CRASH_DETECTED",
                request_id=request_id,
                extra_metadata={"exit_code": exit_code},
            )
            self._record_audit_event(
                db,
                action="SERVICE_CRASH_DETECTED",
                target=entry.spec.service_name,
                outcome="CRASHED",
                request_id=request_id,
                actor_id=actor_id,
            )
        else:
            entry.process = None
            entry.pid = None

    def _to_status(
        self,
        entry: ManagedProcess,
        *,
        registry_mode: str | None = None,
        registry_enabled: bool | None = None,
    ) -> ServiceLifecycleStatus:
        spec = entry.spec
        is_managed = entry.process is not None and entry.process.poll() is None
        return ServiceLifecycleStatus(
            service_name=spec.service_name,
            state=entry.state,
            managed_by_platform=is_managed,
            pid=entry.pid if is_managed else None,
            port=spec.port,
            base_url=spec.base_url,
            health_path=spec.health_path,
            started_at=entry.started_at,
            last_error=entry.last_error,
            registry_mode=registry_mode,
            registry_enabled=registry_enabled,
        )

    def _terminate_child_only(self, entry: ManagedProcess) -> None:
        """Stop ONLY the P5-spawned Popen handle, waiting boundedly before targeted kill."""
        proc = entry.process
        if proc is None:
            return
        try:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=entry.spec.stop_timeout_seconds)
                except Exception:  # noqa: BLE001
                    if proc.poll() is None:
                        proc.kill()
                        proc.wait(timeout=2.0)
        finally:
            entry.process = None
            entry.pid = None
            entry.state = "STOPPED"

    async def get_service_status(
        self,
        service_name: str,
        *,
        db: Session | None = None,
        request_id: str = "lifecycle-status",
    ) -> ServiceLifecycleStatus:
        """Inspect lifecycle state for a single configured service without side effects."""
        self._require_spec(service_name)
        async with self._get_lock(service_name):
            entry = self._managed[service_name]
            self._sync_exit_state(entry, db=db, request_id=request_id)
            mode: str | None = None
            enabled: bool | None = None
            if db is not None:
                try:
                    record = get_service(db, service_name)
                    mode = record.mode
                    enabled = record.enabled
                except Exception:  # noqa: BLE001
                    pass
            return self._to_status(entry, registry_mode=mode, registry_enabled=enabled)

    async def list_statuses(
        self,
        *,
        db: Session | None = None,
        request_id: str = "lifecycle-status",
    ) -> list[ServiceLifecycleStatus]:
        """List safe lifecycle statuses for all allowlisted services."""
        registry_map: dict[str, tuple[str, bool]] = {}
        if db is not None:
            for item in list_services(db):
                registry_map[item.service_name] = (item.mode, item.enabled)

        statuses: list[ServiceLifecycleStatus] = []
        for name in self.catalog:
            async with self._get_lock(name):
                entry = self._managed[name]
                self._sync_exit_state(entry, db=db, request_id=request_id)
                reg = registry_map.get(name)
                statuses.append(
                    self._to_status(
                        entry,
                        registry_mode=reg[0] if reg else None,
                        registry_enabled=reg[1] if reg else None,
                    )
                )
        return statuses

    async def start_service(
        self,
        service_name: str,
        *,
        db: Session | None = None,
        request_id: str = "lifecycle-start",
        actor_id: int | None = None,
    ) -> ServiceLifecycleStatus:
        """Start an allowlisted wrapped service safely with port checks and health readiness."""
        spec = self._require_spec(service_name)
        lock = self._get_lock(service_name)

        async with lock:
            entry = self._managed[service_name]
            self._sync_exit_state(entry, db=db, request_id=request_id, actor_id=actor_id)

            if entry.process is not None and entry.process.poll() is None and entry.state == "RUNNING":
                if await self._health_probe(spec, request_id):
                    entry.last_health_check_at = datetime.now(timezone.utc)
                    return self._to_status(entry)
                # Managed child became unhealthy: clean up that exact child before restart
                self._terminate_child_only(entry)

            if self._port_in_use(spec.host, spec.port):
                entry.state = "UNAVAILABLE"
                entry.last_error = f"Port {spec.port} is occupied by an unmanaged external process."
                log_event(
                    logging.WARNING,
                    "lifecycle.port_conflict",
                    service=service_name,
                    operation="service_start",
                    status="conflict",
                    error_code="LIFECYCLE_PORT_CONFLICT",
                    request_id=request_id,
                    extra_metadata={"port": spec.port},
                )
                self._record_audit_event(
                    db,
                    action="SERVICE_START_FAILED",
                    target=service_name,
                    outcome="CONFLICT",
                    request_id=request_id,
                    actor_id=actor_id,
                )
                raise LifecyclePortConflictError(service_name, spec.port)

            if self._using_default_spawner:
                if not Path(spec.python_executable).exists():
                    entry.state = "UNAVAILABLE"
                    entry.last_error = "Configured Python interpreter was not found."
                    self._record_audit_event(
                        db,
                        action="SERVICE_START_FAILED",
                        target=service_name,
                        outcome="FAILED",
                        request_id=request_id,
                        actor_id=actor_id,
                    )
                    raise LifecycleStartupError(
                        service_name,
                        f"Cannot start '{service_name}': runtime interpreter missing.",
                        retryable=False,
                    )
                if not Path(spec.working_directory).is_dir():
                    entry.state = "UNAVAILABLE"
                    entry.last_error = "Configured working directory was not found."
                    self._record_audit_event(
                        db,
                        action="SERVICE_START_FAILED",
                        target=service_name,
                        outcome="FAILED",
                        request_id=request_id,
                        actor_id=actor_id,
                    )
                    raise LifecycleStartupError(
                        service_name,
                        f"Cannot start '{service_name}': working directory missing.",
                        retryable=False,
                    )

            cmd = [
                spec.python_executable,
                "-m",
                "uvicorn",
                spec.module,
                "--host",
                spec.host,
                "--port",
                str(spec.port),
                "--log-level",
                "warning",
            ]
            child_env = os.environ.copy()
            child_env.update(spec.env)

            entry.state = "STARTING"
            entry.last_error = None
            try:
                proc = self._popen_factory(cmd, spec.working_directory, child_env)
            except OSError as exc:
                entry.state = "UNAVAILABLE"
                entry.last_error = f"Failed to spawn subprocess: {type(exc).__name__}"
                self._record_audit_event(
                    db,
                    action="SERVICE_START_FAILED",
                    target=service_name,
                    outcome="FAILED",
                    request_id=request_id,
                    actor_id=actor_id,
                )
                raise LifecycleStartupError(
                    service_name,
                    f"Failed to launch '{service_name}' process.",
                ) from exc

            entry.process = proc
            entry.pid = getattr(proc, "pid", None)
            entry.started_at = datetime.now(timezone.utc)
            log_event(
                logging.INFO,
                "lifecycle.service_starting",
                service=service_name,
                operation="service_start",
                status="starting",
                request_id=request_id,
                extra_metadata={"port": spec.port, "pid": entry.pid},
            )

            deadline = time.monotonic() + spec.startup_timeout_seconds
            while time.monotonic() < deadline:
                exit_code = proc.poll()
                if exit_code is not None:
                    entry.process = None
                    entry.pid = None
                    entry.state = "UNAVAILABLE"
                    entry.last_error = f"Process terminated during startup with code {exit_code}."
                    log_event(
                        logging.ERROR,
                        "lifecycle.service_start_failed",
                        service=service_name,
                        operation="service_start",
                        status="failed",
                        error_code="LIFECYCLE_STARTUP_FAILED",
                        request_id=request_id,
                        extra_metadata={"exit_code": exit_code},
                    )
                    self._record_audit_event(
                        db,
                        action="SERVICE_START_FAILED",
                        target=service_name,
                        outcome="FAILED",
                        request_id=request_id,
                        actor_id=actor_id,
                    )
                    raise LifecycleStartupError(
                        service_name,
                        f"Service '{service_name}' exited unexpectedly before becoming healthy.",
                    )

                if await self._health_probe(spec, request_id):
                    entry.state = "RUNNING"
                    entry.last_error = None
                    entry.last_health_check_at = datetime.now(timezone.utc)
                    log_event(
                        logging.INFO,
                        "lifecycle.service_started",
                        service=service_name,
                        operation="service_start",
                        status="running",
                        request_id=request_id,
                        extra_metadata={"port": spec.port, "pid": entry.pid},
                    )
                    self._record_audit_event(
                        db,
                        action="SERVICE_START",
                        target=service_name,
                        outcome="STARTED",
                        request_id=request_id,
                        actor_id=actor_id,
                    )
                    return self._to_status(entry)

                await asyncio.sleep(spec.poll_interval_seconds)

            self._terminate_child_only(entry)
            entry.state = "UNAVAILABLE"
            entry.last_error = (
                f"Health check timed out after {spec.startup_timeout_seconds:.1f}s."
            )
            log_event(
                logging.ERROR,
                "lifecycle.service_start_timeout",
                service=service_name,
                operation="service_start",
                status="timeout",
                error_code="LIFECYCLE_STARTUP_FAILED",
                request_id=request_id,
                extra_metadata={"timeout_seconds": spec.startup_timeout_seconds},
            )
            self._record_audit_event(
                db,
                action="SERVICE_START_FAILED",
                target=service_name,
                outcome="TIMEOUT",
                request_id=request_id,
                actor_id=actor_id,
            )
            raise LifecycleStartupError(
                service_name,
                f"Service '{service_name}' did not pass health checks within "
                f"{spec.startup_timeout_seconds:.1f}s.",
            )

    async def stop_service(
        self,
        service_name: str,
        *,
        db: Session | None = None,
        request_id: str = "lifecycle-stop",
        actor_id: int | None = None,
    ) -> ServiceLifecycleStatus:
        """Stop ONLY a P5-managed process for the requested service."""
        spec = self._require_spec(service_name)
        lock = self._get_lock(service_name)

        async with lock:
            entry = self._managed[service_name]
            self._sync_exit_state(entry, db=db, request_id=request_id, actor_id=actor_id)

            if entry.process is None or entry.process.poll() is not None:
                if self._port_in_use(spec.host, spec.port):
                    raise LifecycleNotManagedError(service_name, spec.port)
                entry.process = None
                entry.pid = None
                entry.state = "STOPPED"
                return self._to_status(entry)

            pid = entry.pid
            self._terminate_child_only(entry)
            entry.last_error = None
            log_event(
                logging.INFO,
                "lifecycle.service_stopped",
                service=service_name,
                operation="service_stop",
                status="stopped",
                request_id=request_id,
                extra_metadata={"pid": pid},
            )
            self._record_audit_event(
                db,
                action="SERVICE_STOP",
                target=service_name,
                outcome="STOPPED",
                request_id=request_id,
                actor_id=actor_id,
            )
            return self._to_status(entry)

    async def stop_all(
        self,
        *,
        db: Session | None = None,
        request_id: str = "lifecycle-shutdown",
        actor_id: int | None = None,
    ) -> list[str]:
        """Stop all currently P5-managed child services on application shutdown."""
        stopped: list[str] = []
        for service_name, entry in list(self._managed.items()):
            if entry.process is None:
                continue
            try:
                async with self._get_lock(service_name):
                    if entry.process is not None and entry.process.poll() is None:
                        pid = entry.pid
                        self._terminate_child_only(entry)
                        stopped.append(service_name)
                        log_event(
                            logging.INFO,
                            "lifecycle.shutdown_stopped_service",
                            service=service_name,
                            operation="service_shutdown",
                            status="stopped",
                            request_id=request_id,
                            extra_metadata={"pid": pid},
                        )
                        self._record_audit_event(
                            db,
                            action="SERVICE_STOP",
                            target=service_name,
                            outcome="SHUTDOWN_STOPPED",
                            request_id=request_id,
                            actor_id=actor_id,
                        )
                    else:
                        entry.process = None
                        entry.pid = None
                        entry.state = "STOPPED"
            except Exception as exc:  # noqa: BLE001
                log_event(
                    logging.WARNING,
                    "lifecycle.shutdown_stop_error",
                    service=service_name,
                    operation="service_shutdown",
                    status="error",
                    request_id=request_id,
                    extra_metadata={"error": type(exc).__name__},
                )
        return stopped

    async def ensure_service_ready(
        self,
        db: Session,
        service_name: str,
        *,
        request_id: str = "",
        actor_id: int | None = None,
    ) -> None:
        """Ensure an enabled `mode=real` managed service is running and healthy before use."""
        record = require_enabled_service(db, service_name)
        if record.mode != "real":
            return

        spec = self.catalog.get(service_name)
        if spec is None:
            return
        if record.base_url.rstrip("/") != spec.base_url:
            return
        if not self.settings.lifecycle_auto_start:
            return

        await self.start_service(
            service_name,
            db=db,
            request_id=request_id or "lifecycle-auto",
            actor_id=actor_id,
        )

    async def ensure_services_for_workflow(
        self,
        db: Session,
        workflow_type: str,
        *,
        has_voice_query: bool = False,
        request_id: str = "",
        actor_id: int | None = None,
    ) -> list[str]:
        """Selectively start only the enabled real services needed for a workflow."""
        required = list(WORKFLOW_BASE_SERVICES.get(workflow_type, ()))
        if has_voice_query and "voice-ai" not in required:
            required.append("voice-ai")

        checked: list[str] = []
        for service_name in required:
            record = get_service(db, service_name)
            if not record.enabled:
                continue
            await self.ensure_service_ready(
                db,
                service_name,
                request_id=request_id,
                actor_id=actor_id,
            )
            checked.append(service_name)
        return checked
