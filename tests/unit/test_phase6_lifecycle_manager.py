"""Unit tests for Phase 6B ServiceLifecycleManager using controlled subprocess mocks."""

import asyncio
from datetime import datetime, timezone

import pytest

from app.core.config import Settings
from app.services.lifecycle import (
    LifecycleConfigurationError,
    LifecycleNotManagedError,
    LifecyclePortConflictError,
    LifecycleStartupError,
    ServiceLifecycleManager,
    ServiceRuntimeSpec,
)


class _FakeProcess:
    def __init__(self, pid: int, *, poll_sequence: list[int | None] | None = None) -> None:
        self.pid = pid
        self._poll_sequence = list(poll_sequence) if poll_sequence is not None else []
        self._returncode: int | None = None
        self.terminated = False
        self.killed = False

    def poll(self) -> int | None:
        if self._poll_sequence:
            val = self._poll_sequence.pop(0)
            if val is not None:
                self._returncode = val
            return self._returncode
        return self._returncode

    def terminate(self) -> None:
        self.terminated = True
        self._returncode = 0

    def kill(self) -> None:
        self.killed = True
        self._returncode = -9

    def wait(self, timeout: float | None = None) -> int:
        if self._returncode is None:
            self._returncode = 0
        return self._returncode


def _sample_catalog() -> dict[str, ServiceRuntimeSpec]:
    return {
        "document-intelligence": ServiceRuntimeSpec(
            service_name="document-intelligence",
            python_executable="python",
            working_directory=".",
            module="service_wrappers.p1_document_wrapper:app",
            host="127.0.0.1",
            port=8011,
            health_path="/health",
            startup_timeout_seconds=0.35,
            poll_interval_seconds=0.05,
            stop_timeout_seconds=0.2,
            env={"P1_FLAG": "1"},
        ),
        "risk-ai": ServiceRuntimeSpec(
            service_name="risk-ai",
            python_executable="python",
            working_directory=".",
            module="service_wrappers.p2_risk_wrapper:app",
            host="127.0.0.1",
            port=8012,
            health_path="/health",
            startup_timeout_seconds=0.35,
            poll_interval_seconds=0.05,
            stop_timeout_seconds=0.2,
            env={},
        ),
    }


def _make_settings(*, workers: int = 1) -> Settings:
    return Settings(
        app_env="test",
        lifecycle_workers=workers,
        jwt_secret_key="x" * 32,
    )


def test_single_worker_guard_rejects_multiworker_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(LifecycleConfigurationError):
        ServiceLifecycleManager(_make_settings(workers=2), catalog=_sample_catalog())

    monkeypatch.setenv("WEB_CONCURRENCY", "2")
    with pytest.raises(LifecycleConfigurationError):
        ServiceLifecycleManager(_make_settings(workers=1), catalog=_sample_catalog())


@pytest.mark.anyio
async def test_start_duplicate_prevention_and_safe_stop() -> None:
    spawned: list[_FakeProcess] = []
    ports_open: set[int] = set()

    def popen_factory(args, cwd, env):
        proc = _FakeProcess(pid=1001 + len(spawned))
        spawned.append(proc)
        ports_open.add(8011)
        return proc

    async def health_probe(spec: ServiceRuntimeSpec, req_id: str) -> bool:
        return spec.port in ports_open

    manager = ServiceLifecycleManager(
        _make_settings(),
        catalog=_sample_catalog(),
        popen_factory=popen_factory,
        port_in_use_fn=lambda host, port: port in ports_open,
        health_probe_fn=health_probe,
    )

    first = await manager.start_service("document-intelligence", request_id="req_start_1")
    assert first.state == "RUNNING"
    assert first.managed_by_platform is True
    assert first.pid == 1001
    assert len(spawned) == 1

    # Duplicate start must reuse active process without spawning a second child
    second = await manager.start_service("document-intelligence", request_id="req_start_2")
    assert second.pid == 1001
    assert len(spawned) == 1

    stopped = await manager.stop_service("document-intelligence", request_id="req_stop_1")
    assert stopped.state == "STOPPED"
    assert stopped.managed_by_platform is False
    assert spawned[0].terminated is True


@pytest.mark.anyio
async def test_concurrent_starts_spawn_only_once() -> None:
    spawned: list[_FakeProcess] = []

    def popen_factory(args, cwd, env):
        proc = _FakeProcess(pid=2001 + len(spawned))
        spawned.append(proc)
        return proc

    async def slow_health(spec: ServiceRuntimeSpec, req_id: str) -> bool:
        await asyncio.sleep(0.05)
        return True

    manager = ServiceLifecycleManager(
        _make_settings(),
        catalog=_sample_catalog(),
        popen_factory=popen_factory,
        port_in_use_fn=lambda host, port: False,
        health_probe_fn=slow_health,
    )

    results = await asyncio.gather(
        manager.start_service("risk-ai", request_id="req_c1"),
        manager.start_service("risk-ai", request_id="req_c2"),
        manager.start_service("risk-ai", request_id="req_c3"),
    )
    assert len(spawned) == 1
    assert all(item.pid == 2001 and item.state == "RUNNING" for item in results)
    await manager.stop_all()


@pytest.mark.anyio
async def test_external_port_conflict_refuses_launch_and_stop() -> None:
    spawn_called = False

    def popen_factory(args, cwd, env):
        nonlocal spawn_called
        spawn_called = True
        return _FakeProcess(pid=3001)

    manager = ServiceLifecycleManager(
        _make_settings(),
        catalog=_sample_catalog(),
        popen_factory=popen_factory,
        port_in_use_fn=lambda host, port: port == 8011,
        health_probe_fn=lambda spec, req_id: asyncio.sleep(0, result=True),
    )

    with pytest.raises(LifecyclePortConflictError):
        await manager.start_service("document-intelligence", request_id="req_conflict")
    assert spawn_called is False

    # Must NEVER attempt to stop an unmanaged external listener on port 8011
    with pytest.raises(LifecycleNotManagedError):
        await manager.stop_service("document-intelligence", request_id="req_stop_unmanaged")


@pytest.mark.anyio
async def test_health_readiness_timeout_cleans_up_spawned_child() -> None:
    proc = _FakeProcess(pid=4001)

    async def never_healthy(spec: ServiceRuntimeSpec, req_id: str) -> bool:
        return False

    manager = ServiceLifecycleManager(
        _make_settings(),
        catalog=_sample_catalog(),
        popen_factory=lambda args, cwd, env: proc,
        port_in_use_fn=lambda host, port: False,
        health_probe_fn=never_healthy,
    )

    with pytest.raises(LifecycleStartupError):
        await manager.start_service("document-intelligence", request_id="req_timeout")

    assert proc.terminated is True
    status = await manager.get_service_status("document-intelligence")
    assert status.state == "UNAVAILABLE"
    assert status.managed_by_platform is False


@pytest.mark.anyio
async def test_unexpected_process_exit_detected_on_status_check() -> None:
    proc = _FakeProcess(pid=5001)

    async def healthy(spec: ServiceRuntimeSpec, req_id: str) -> bool:
        return True

    manager = ServiceLifecycleManager(
        _make_settings(),
        catalog=_sample_catalog(),
        popen_factory=lambda args, cwd, env: proc,
        port_in_use_fn=lambda host, port: False,
        health_probe_fn=healthy,
    )

    await manager.start_service("risk-ai", request_id="req_live")
    # Simulate sudden child process termination outside stop_service()
    proc._returncode = 137

    status = await manager.get_service_status("risk-ai", request_id="req_poll")
    assert status.state == "UNAVAILABLE"
    assert status.managed_by_platform is False
    assert "137" in (status.last_error or "")


@pytest.mark.anyio
async def test_stop_all_terminates_only_managed_processes() -> None:
    proc_p1 = _FakeProcess(pid=6001)

    async def healthy(spec: ServiceRuntimeSpec, req_id: str) -> bool:
        return True

    manager = ServiceLifecycleManager(
        _make_settings(),
        catalog=_sample_catalog(),
        popen_factory=lambda args, cwd, env: proc_p1,
        # Simulate unmanaged service listening on 8012 while 8011 is free initially
        port_in_use_fn=lambda host, port: port == 8012,
        health_probe_fn=healthy,
    )
    await manager.start_service("document-intelligence", request_id="req_p1_only")

    stopped = await manager.stop_all(request_id="req_shutdown")
    assert stopped == ["document-intelligence"]
    assert proc_p1.terminated is True
    assert manager._managed["risk-ai"].process is None
