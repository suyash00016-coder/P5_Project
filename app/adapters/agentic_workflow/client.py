"""Async HTTPX adapter for the Agentic Workflow (Project 4) service."""

from typing import Literal

import httpx

from app.adapters.base import BaseHTTPXAdapter
from app.core.config import Settings
from app.schemas.workflow import WorkflowCaseData, WorkflowCaseRequest


class AgenticWorkflowAdapter(BaseHTTPXAdapter):
    """Thin integration adapter isolating Project 4 Agentic Workflow."""

    service_name = "agentic-workflow"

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
            base_url=base_url or settings.agentic_workflow_base_url,
            mode=mode or settings.agentic_workflow_mode,
            connect_timeout_seconds=settings.agentic_workflow_connect_timeout_seconds,
            read_timeout_seconds=settings.agentic_workflow_read_timeout_seconds,
            health_path=health_path or settings.agentic_workflow_health_path,
            http_client=http_client,
        )
        self._cases_path = settings.agentic_workflow_cases_path

    async def create_case(
        self,
        request_payload: WorkflowCaseRequest,
        request_id: str,
    ) -> tuple[WorkflowCaseData, float]:
        """Forward a bounded case workflow request and validate the response."""
        return await self._post_envelope(
            path=self._cases_path,
            request_body=request_payload.model_dump(mode="json"),
            data_model=WorkflowCaseData,
            request_id=request_id,
            operation="create_case",
            log_metadata={"case_reference": request_payload.case_reference},
        )
