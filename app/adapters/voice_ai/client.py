"""Async HTTPX adapter for the Multilingual Voice AI (Project 3) service."""

from typing import Literal

import httpx

from app.adapters.base import BaseHTTPXAdapter
from app.core.config import Settings
from app.schemas.voice import VoiceAssistData, VoiceAssistRequest


class VoiceAIAdapter(BaseHTTPXAdapter):
    """Thin integration adapter isolating Project 3 Multilingual Voice AI."""

    service_name = "voice-ai"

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
            base_url=base_url or settings.voice_ai_base_url,
            mode=mode or settings.voice_ai_mode,
            connect_timeout_seconds=settings.voice_ai_connect_timeout_seconds,
            read_timeout_seconds=settings.voice_ai_read_timeout_seconds,
            health_path=health_path or settings.voice_ai_health_path,
            http_client=http_client,
        )
        self._assist_path = settings.voice_ai_assist_path

    async def assist(
        self,
        request_payload: VoiceAssistRequest,
        request_id: str,
    ) -> tuple[VoiceAssistData, float]:
        """Forward an explicit text/transcript query and validate the response."""
        return await self._post_envelope(
            path=self._assist_path,
            request_body=request_payload.model_dump(mode="json"),
            data_model=VoiceAssistData,
            request_id=request_id,
            operation="assist",
            log_metadata={
                "session_id": request_payload.session_id,
                "language": request_payload.language,
            },
        )
