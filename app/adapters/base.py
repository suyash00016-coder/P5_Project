"""Shared base HTTPX adapter and standardized error definitions."""

import logging
import time
from typing import Any, Literal, TypeVar

import httpx
from pydantic import BaseModel, ValidationError

from app.observability.logging import log_event
from app.observability.request_id import REQUEST_ID_HEADER
from app.schemas.common import APIResponse
from app.schemas.document import DownstreamHealthResponse
from app.schemas.health import DependencyHealth

PayloadT = TypeVar("PayloadT", bound=BaseModel)


class PlatformAdapterError(Exception):
    """Normalized exception raised when a downstream AI service call fails."""

    def __init__(
        self,
        *,
        service_name: str = "platform-adapter",
        code: str,
        message: str,
        http_status: int,
        retryable: bool,
        mode: Literal["mock", "real"],
    ) -> None:
        super().__init__(message)
        self.service_name = service_name
        self.code = code
        self.message = message
        self.http_status = http_status
        self.retryable = retryable
        self.mode = mode


class BaseHTTPXAdapter:
    """Reusable async HTTPX adapter handling timeouts, request IDs, and error normalization."""

    service_name: str = "base-adapter"

    def __init__(
        self,
        *,
        base_url: str,
        mode: Literal["mock", "real"],
        connect_timeout_seconds: float,
        read_timeout_seconds: float,
        health_path: str,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self._base_url = base_url
        self._mode: Literal["mock", "real"] = mode
        self._health_path = health_path
        self._http_client = http_client
        self._timeout = httpx.Timeout(
            connect=connect_timeout_seconds,
            read=read_timeout_seconds,
            write=read_timeout_seconds,
            pool=connect_timeout_seconds,
        )

    def _build_client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(base_url=self._base_url, timeout=self._timeout)

    async def health_check(self, request_id: str) -> DependencyHealth:
        """Check downstream service health without raising unhandled exceptions."""
        start = time.perf_counter()
        headers = {REQUEST_ID_HEADER: request_id}

        try:
            if self._http_client is not None:
                response = await self._http_client.get(
                    self._health_path,
                    headers=headers,
                    timeout=self._timeout,
                )
            else:
                async with self._build_client() as client:
                    response = await client.get(self._health_path, headers=headers)

            latency_ms = round((time.perf_counter() - start) * 1000.0, 2)
            if response.status_code >= 500:
                return DependencyHealth(
                    service_name=self.service_name,
                    status="unavailable",
                    mode=self._mode,
                    latency_ms=latency_ms,
                    error_code="SERVICE_UNAVAILABLE",
                    detail="Downstream service returned a server error",
                )
            if response.status_code >= 400:
                return DependencyHealth(
                    service_name=self.service_name,
                    status="degraded",
                    mode=self._mode,
                    latency_ms=latency_ms,
                    error_code="HEALTH_CHECK_REJECTED",
                    detail=f"Downstream health endpoint returned HTTP {response.status_code}",
                )

            payload = DownstreamHealthResponse.model_validate(response.json())
            if self._mode == "real" and payload.mode == "mock":
                return DependencyHealth(
                    service_name=self.service_name,
                    status="degraded",
                    mode=self._mode,
                    latency_ms=latency_ms,
                    error_code="MODE_MISMATCH",
                    detail="Configured real mode received mock health response",
                )

            return DependencyHealth(
                service_name=self.service_name,
                status=payload.status,
                mode=payload.mode,
                latency_ms=latency_ms,
            )
        except httpx.TimeoutException:
            latency_ms = round((time.perf_counter() - start) * 1000.0, 2)
            return DependencyHealth(
                service_name=self.service_name,
                status="unavailable",
                mode=self._mode,
                latency_ms=latency_ms,
                error_code="SERVICE_TIMEOUT",
                detail=f"Downstream {self.service_name} health check timed out",
            )
        except httpx.RequestError:
            latency_ms = round((time.perf_counter() - start) * 1000.0, 2)
            return DependencyHealth(
                service_name=self.service_name,
                status="unavailable",
                mode=self._mode,
                latency_ms=latency_ms,
                error_code="SERVICE_UNAVAILABLE",
                detail=f"Downstream {self.service_name} service is unreachable",
            )
        except (ValueError, ValidationError):
            latency_ms = round((time.perf_counter() - start) * 1000.0, 2)
            return DependencyHealth(
                service_name=self.service_name,
                status="degraded",
                mode=self._mode,
                latency_ms=latency_ms,
                error_code="INVALID_DOWNSTREAM_RESPONSE",
                detail="Downstream health response failed contract validation",
            )

    async def _post_envelope(
        self,
        *,
        path: str,
        request_body: dict[str, Any],
        data_model: type[PayloadT],
        request_id: str,
        operation: str,
        log_metadata: dict[str, Any] | None = None,
    ) -> tuple[PayloadT, float]:
        """POST JSON to a downstream service expecting a standard APIResponse envelope."""
        start = time.perf_counter()
        headers = {REQUEST_ID_HEADER: request_id}

        try:
            if self._http_client is not None:
                response = await self._http_client.post(
                    path,
                    json=request_body,
                    headers=headers,
                    timeout=self._timeout,
                )
            else:
                async with self._build_client() as client:
                    response = await client.post(
                        path,
                        json=request_body,
                        headers=headers,
                    )
        except httpx.TimeoutException as exc:
            duration_ms = round((time.perf_counter() - start) * 1000.0, 2)
            self._log_call(
                request_id=request_id,
                operation=operation,
                status="error",
                duration_ms=duration_ms,
                error_code="SERVICE_TIMEOUT",
                log_metadata=log_metadata,
            )
            raise PlatformAdapterError(
                service_name=self.service_name,
                code="SERVICE_TIMEOUT",
                message=f"Downstream {self.service_name} service timed out.",
                http_status=504,
                retryable=True,
                mode=self._mode,
            ) from exc
        except httpx.RequestError as exc:
            duration_ms = round((time.perf_counter() - start) * 1000.0, 2)
            self._log_call(
                request_id=request_id,
                operation=operation,
                status="error",
                duration_ms=duration_ms,
                error_code="SERVICE_UNAVAILABLE",
                log_metadata=log_metadata,
            )
            raise PlatformAdapterError(
                service_name=self.service_name,
                code="SERVICE_UNAVAILABLE",
                message=f"Downstream {self.service_name} service is unavailable.",
                http_status=503,
                retryable=True,
                mode=self._mode,
            ) from exc

        duration_ms = round((time.perf_counter() - start) * 1000.0, 2)

        if response.status_code >= 500:
            self._log_call(
                request_id=request_id,
                operation=operation,
                status="error",
                duration_ms=duration_ms,
                error_code="SERVICE_UNAVAILABLE",
                log_metadata=log_metadata,
            )
            raise PlatformAdapterError(
                service_name=self.service_name,
                code="SERVICE_UNAVAILABLE",
                message=f"Downstream {self.service_name} service returned a server error.",
                http_status=503,
                retryable=True,
                mode=self._mode,
            )

        if 400 <= response.status_code < 500:
            self._log_call(
                request_id=request_id,
                operation=operation,
                status="error",
                duration_ms=duration_ms,
                error_code="DOWNSTREAM_REJECTED",
                log_metadata=log_metadata,
            )
            raise PlatformAdapterError(
                service_name=self.service_name,
                code="DOWNSTREAM_REJECTED",
                message=f"Downstream {self.service_name} service rejected the request.",
                http_status=422,
                retryable=False,
                mode=self._mode,
            )

        try:
            envelope = APIResponse[data_model].model_validate(response.json())
        except (ValueError, ValidationError) as exc:
            self._log_call(
                request_id=request_id,
                operation=operation,
                status="error",
                duration_ms=duration_ms,
                error_code="INVALID_DOWNSTREAM_RESPONSE",
                log_metadata=log_metadata,
            )
            raise PlatformAdapterError(
                service_name=self.service_name,
                code="INVALID_DOWNSTREAM_RESPONSE",
                message=f"Downstream {self.service_name} service returned an invalid response.",
                http_status=502,
                retryable=False,
                mode=self._mode,
            ) from exc

        if envelope.status != "success" or envelope.data is None:
            self._log_call(
                request_id=request_id,
                operation=operation,
                status="error",
                duration_ms=duration_ms,
                error_code="INVALID_DOWNSTREAM_RESPONSE",
                log_metadata=log_metadata,
            )
            raise PlatformAdapterError(
                service_name=self.service_name,
                code="INVALID_DOWNSTREAM_RESPONSE",
                message=f"Downstream {self.service_name} response lacked success payload.",
                http_status=502,
                retryable=False,
                mode=self._mode,
            )

        downstream_mode = getattr(envelope.data, "service_mode", None)
        if self._mode == "real" and downstream_mode == "mock":
            self._log_call(
                request_id=request_id,
                operation=operation,
                status="error",
                duration_ms=duration_ms,
                error_code="MODE_MISMATCH",
                log_metadata=log_metadata,
            )
            raise PlatformAdapterError(
                service_name=self.service_name,
                code="MODE_MISMATCH",
                message=f"Real {self.service_name} mode cannot accept mock responses.",
                http_status=502,
                retryable=False,
                mode=self._mode,
            )

        self._log_call(
            request_id=request_id,
            operation=operation,
            status="success",
            duration_ms=duration_ms,
            error_code=None,
            log_metadata=log_metadata,
        )
        return envelope.data, duration_ms

    def _log_call(
        self,
        *,
        request_id: str,
        operation: str,
        status: str,
        duration_ms: float,
        error_code: str | None,
        log_metadata: dict[str, Any] | None = None,
    ) -> None:
        meta = dict(log_metadata or {})
        meta["mode"] = self._mode
        log_event(
            logging.INFO if status == "success" else logging.WARNING,
            f"{self.service_name} adapter call finished",
            service=self.service_name,
            operation=operation,
            status=status,
            duration_ms=duration_ms,
            error_code=error_code,
            request_id=request_id,
            extra_metadata=meta,
        )
