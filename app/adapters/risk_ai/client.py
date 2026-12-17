"""Async HTTPX adapter for the Explainable Credit Risk (Project 2) service."""

from typing import Literal

import httpx

from app.adapters.base import BaseHTTPXAdapter
from app.core.config import Settings
from app.schemas.risk import RiskEvaluateData, RiskEvaluateRequest


class RiskAIAdapter(BaseHTTPXAdapter):
    """Thin integration adapter isolating Project 2 Explainable Credit Risk."""

    service_name = "risk-ai"

    def __init__(
        self,
        settings: Settings,
        http_client: httpx.AsyncClient | None = None,
        *,
        base_url: str | None = None,
        mode: Literal["mock", "real"] | None = None,
        health_path: str | None = None,
    ) -> None:
        super().__init__(
            base_url=base_url or settings.risk_ai_base_url,
            mode=mode or settings.risk_ai_mode,
            connect_timeout_seconds=settings.risk_ai_connect_timeout_seconds,
            read_timeout_seconds=settings.risk_ai_read_timeout_seconds,
            health_path=health_path or settings.risk_ai_health_path,
            http_client=http_client,
        )
        self._evaluate_path = settings.risk_ai_evaluate_path

    async def evaluate(
        self,
        request_payload: RiskEvaluateRequest,
        request_id: str,
    ) -> tuple[RiskEvaluateData, float]:
        """Forward a synthetic risk evaluation request and validate the response."""
        return await self._post_envelope(
            path=self._evaluate_path,
            request_body=request_payload.model_dump(mode="json"),
            data_model=RiskEvaluateData,
            request_id=request_id,
            operation="evaluate",
            log_metadata={"case_id": request_payload.case_id},
        )
