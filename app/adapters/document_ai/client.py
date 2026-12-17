"""Async HTTPX adapter for the Document Intelligence (Project 1) service."""

import logging
import time
from typing import Literal

import httpx
from pydantic import ValidationError

from app.adapters.document_ai.exceptions import DocumentAIAdapterError
from app.core.config import Settings
from app.observability.logging import log_event
from app.observability.request_id import REQUEST_ID_HEADER
from app.schemas.document import (
    DocumentExtractData,
    DocumentExtractRequest,
    DownstreamDocumentExtractResponse,
    DownstreamHealthResponse,
)
from app.schemas.health import DependencyHealth


class DocumentAIAdapter:
    """Thin HTTPX integration adapter isolating Project 1 Document Intelligence."""

    service_name = "document-intelligence"

    def __init__(
        self,
        settings: Settings,
        http_client: httpx.AsyncClient | None = None,
        *,
        base_url: str | None = None,
        mode: Literal["mock", "real"] | None = None,
        health_path: str | None = None,
    ) -> None:
        self._settings = settings
        self._http_client = http_client
        self._base_url = base_url or settings.document_ai_base_url
        self._mode: Literal["mock", "real"] = mode or settings.document_ai_mode
        self._health_path = health_path or settings.document_ai_health_path
        self._timeout = httpx.Timeout(
            connect=settings.document_ai_connect_timeout_seconds,
            read=settings.document_ai_read_timeout_seconds,
            write=settings.document_ai_read_timeout_seconds,
            pool=settings.document_ai_connect_timeout_seconds,
        )

    def _build_client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            base_url=self._base_url,
            timeout=self._timeout,
        )

    async def health_check(self, request_id: str) -> DependencyHealth:
        """Check downstream Document Intelligence health without raising unhandled errors."""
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
                    response = await client.get(
                        self._health_path,
                        headers=headers,
                    )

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
                detail="Downstream Document Intelligence health check timed out",
            )
        except httpx.RequestError:
            latency_ms = round((time.perf_counter() - start) * 1000.0, 2)
            return DependencyHealth(
                service_name=self.service_name,
                status="unavailable",
                mode=self._mode,
                latency_ms=latency_ms,
                error_code="SERVICE_UNAVAILABLE",
                detail="Downstream Document Intelligence service is unreachable",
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

    async def extract(
        self,
        request_payload: DocumentExtractRequest,
        request_id: str,
    ) -> tuple[DocumentExtractData, float]:
        """Forward a synthetic document extraction request and validate the response."""
        return await self._send_extract_payload(
            outbound_body=request_payload.model_dump(mode="json"),
            document_id=request_payload.document_id,
            request_id=request_id,
        )

    async def extract_uploaded(
        self,
        *,
        document_id: str,
        document_type: str,
        filename: str,
        content_type: str,
        content_payload: str,
        request_id: str,
    ) -> tuple[DocumentExtractData, float]:
        """Forward a validated multipart-uploaded document with OCR-safe read timeout."""
        upload_timeout = httpx.Timeout(
            connect=self._settings.document_ai_connect_timeout_seconds,
            read=max(self._settings.document_ai_read_timeout_seconds, 20.0),
            write=max(self._settings.document_ai_read_timeout_seconds, 10.0),
            pool=self._settings.document_ai_connect_timeout_seconds,
        )
        outbound_body = {
            "document_id": document_id,
            "document_type": document_type,
            "filename": filename,
            "content_type": content_type,
            "content": content_payload,
            "metadata": {"source": "multipart_upload"},
        }
        return await self._send_extract_payload(
            outbound_body=outbound_body,
            document_id=document_id,
            request_id=request_id,
            timeout_override=upload_timeout,
        )

    async def _send_extract_payload(
        self,
        *,
        outbound_body: dict[str, object],
        document_id: str,
        request_id: str,
        timeout_override: httpx.Timeout | None = None,
    ) -> tuple[DocumentExtractData, float]:
        start = time.perf_counter()
        headers = {REQUEST_ID_HEADER: request_id}
        active_timeout = timeout_override or self._timeout

        try:
            if self._http_client is not None:
                response = await self._http_client.post(
                    self._settings.document_ai_extract_path,
                    json=outbound_body,
                    headers=headers,
                    timeout=active_timeout,
                )
            else:
                async with httpx.AsyncClient(
                    base_url=self._base_url, timeout=active_timeout
                ) as client:
                    response = await client.post(
                        self._settings.document_ai_extract_path,
                        json=outbound_body,
                        headers=headers,
                    )
        except httpx.TimeoutException as exc:
            duration_ms = round((time.perf_counter() - start) * 1000.0, 2)
            self._log_adapter_call(
                request_id=request_id,
                document_id=document_id,
                status="error",
                duration_ms=duration_ms,
                error_code="SERVICE_TIMEOUT",
            )
            raise DocumentAIAdapterError(
                code="SERVICE_TIMEOUT",
                message="Downstream Document Intelligence service timed out.",
                http_status=504,
                retryable=True,
                mode=self._mode,
            ) from exc
        except httpx.RequestError as exc:
            duration_ms = round((time.perf_counter() - start) * 1000.0, 2)
            self._log_adapter_call(
                request_id=request_id,
                document_id=document_id,
                status="error",
                duration_ms=duration_ms,
                error_code="SERVICE_UNAVAILABLE",
            )
            raise DocumentAIAdapterError(
                code="SERVICE_UNAVAILABLE",
                message="Downstream Document Intelligence service is unavailable.",
                http_status=503,
                retryable=True,
                mode=self._mode,
            ) from exc

        duration_ms = round((time.perf_counter() - start) * 1000.0, 2)

        if response.status_code >= 500:
            self._log_adapter_call(
                request_id=request_id,
                document_id=document_id,
                status="error",
                duration_ms=duration_ms,
                error_code="SERVICE_UNAVAILABLE",
            )
            raise DocumentAIAdapterError(
                code="SERVICE_UNAVAILABLE",
                message="Downstream Document Intelligence service returned a server error.",
                http_status=503,
                retryable=True,
                mode=self._mode,
            )

        if 400 <= response.status_code < 500:
            self._log_adapter_call(
                request_id=request_id,
                document_id=document_id,
                status="error",
                duration_ms=duration_ms,
                error_code="DOWNSTREAM_REJECTED",
            )
            raise DocumentAIAdapterError(
                code="DOWNSTREAM_REJECTED",
                message="Downstream Document Intelligence service rejected the request.",
                http_status=422,
                retryable=False,
                mode=self._mode,
            )

        try:
            raw_json = response.json()
            validated = DownstreamDocumentExtractResponse.model_validate(raw_json)
        except (ValueError, ValidationError) as exc:
            self._log_adapter_call(
                request_id=request_id,
                document_id=document_id,
                status="error",
                duration_ms=duration_ms,
                error_code="INVALID_DOWNSTREAM_RESPONSE",
            )
            raise DocumentAIAdapterError(
                code="INVALID_DOWNSTREAM_RESPONSE",
                message="Downstream Document Intelligence service returned an invalid response.",
                http_status=502,
                retryable=False,
                mode=self._mode,
            ) from exc

        if self._mode == "real" and validated.mode == "mock":
            self._log_adapter_call(
                request_id=request_id,
                document_id=document_id,
                status="error",
                duration_ms=duration_ms,
                error_code="MODE_MISMATCH",
            )
            raise DocumentAIAdapterError(
                code="MODE_MISMATCH",
                message="Real Document Intelligence mode cannot accept mock responses.",
                http_status=502,
                retryable=False,
                mode=self._mode,
            )

        self._log_adapter_call(
            request_id=request_id,
            document_id=document_id,
            status="success",
            duration_ms=duration_ms,
            error_code=None,
        )

        normalized = DocumentExtractData(
            document_id=validated.document_id,
            document_type=validated.document_type,
            extracted_fields=validated.extracted_fields,
            confidence_scores=validated.confidence_scores,
            warnings=validated.warnings,
            synthetic_data=validated.synthetic,
            service_mode=validated.mode,
        )
        return normalized, duration_ms

    def _log_adapter_call(
        self,
        *,
        request_id: str,
        document_id: str,
        status: str,
        duration_ms: float,
        error_code: str | None,
    ) -> None:
        level = logging.INFO if status == "success" else logging.WARNING
        log_event(
            level,
            "Document AI adapter call finished",
            service=self.service_name,
            operation="extract",
            status=status,
            duration_ms=duration_ms,
            error_code=error_code,
            request_id=request_id,
            extra_metadata={"document_id": document_id, "mode": self._mode},
        )
