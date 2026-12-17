"""Standardized exceptions raised by the Document AI adapter."""

from typing import Literal

from app.adapters.base import PlatformAdapterError


class DocumentAIAdapterError(PlatformAdapterError):
    """Normalized error translated from downstream Document Intelligence failures."""

    def __init__(
        self,
        *,
        code: str,
        message: str,
        http_status: int,
        retryable: bool,
        mode: Literal["mock", "real"],
    ) -> None:
        super().__init__(
            service_name="document-intelligence",
            code=code,
            message=message,
            http_status=http_status,
            retryable=retryable,
            mode=mode,
        )
